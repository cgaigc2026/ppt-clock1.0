"""主持台主控窗口。"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QSize, QRectF
from PySide6.QtGui import (
    QFont, QShortcut, QKeySequence, QAction, QBrush, QColor, QPainter, QPainterPath, QPen,
)
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QSpinBox, QComboBox, QListWidget, QListWidgetItem, QFrame, QSplitter,
    QFileDialog, QDialog, QTextEdit,
)

from core.timer_engine import TimerEngine, Speaker, fmt, warn_level
from core import paths
from ui.dialogs import confirm, notice

QSS = """
QWidget { color: #E6EBF2; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QMainWindow, QWidget#root { background: #0E1015; }
QFrame#panel {
    background: #151A22; border: 1px solid #232B38; border-radius: 12px;
}
QLabel#h1 { font-size: 15px; font-weight: 700; }
QLabel#sub { color: #8B96A7; font-size: 12px; }
QLabel#bigTime { font-family: "Bahnschrift"; font-size: 62px; font-weight: 600; color: #EFF4FA; }
QLabel#speakerName { font-size: 17px; font-weight: 700; }
QLabel#kpi { font-family: "Bahnschrift"; font-size: 17px; color: #EFF4FA; }

QPushButton {
    background: #1D242F; border: 1px solid #2C3545; border-radius: 8px;
    padding: 8px 14px; color: #D8DFE9;
}
QPushButton:hover { background: #26303D; border-color: #3A465A; }
QPushButton:pressed { background: #1A212B; }
QPushButton:disabled { color: #5A6474; border-color: #232B38; background: #171C24; }

QPushButton#primary {
    background: #38D39F; border: 1px solid #38D39F; color: #06231A; font-weight: 700;
}
QPushButton#primary:hover { background: #4BE0AE; }
QPushButton#danger { background: #2A1A1A; border-color: #5C2B27; color: #FF8B80; }
QPushButton#danger:hover { background: #351F1E; }
QPushButton#mini { padding: 5px 10px; font-size: 12px; }

QLineEdit, QSpinBox, QComboBox {
    background: #10151C; border: 1px solid #2A3341; border-radius: 8px;
    padding: 7px 10px; selection-background-color: #38D39F;
}
QLineEdit:focus, QSpinBox:focus { border-color: #38D39F; }

QListWidget {
    background: transparent; border: none; outline: none;
}
QListWidget::item {
    padding: 10px 12px; border-radius: 8px; color: #C6CFDC; margin-bottom: 3px;
}
QListWidget::item:hover { background: #1C232E; }
QListWidget::item:selected { background: #1F3A33; color: #EAF7F2; }

QSplitter::handle { background: transparent; width: 10px; }
QTextEdit {
    background: #10151C; border: 1px solid #2A3341; border-radius: 8px;
    font-family: "Consolas"; font-size: 12px;
}
"""


class QRDialog(QDialog):
    """遥控地址二维码。装了 segno 就画码，没装就放大字。"""

    def __init__(self, url: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("手机遥控")
        self.setStyleSheet(QSS + "QDialog{background:#0E1015;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        title = QLabel("手机扫码遥控")
        title.setObjectName("h1")
        layout_row = QHBoxLayout()
        layout_row.addWidget(title)
        lay.addLayout(layout_row)

        body = QHBoxLayout()
        body.setSpacing(18)

        holder = QFrame()
        holder.setFixedSize(260, 260)
        holder.setStyleSheet("background:#FFFFFF;border-radius:10px;")
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(12, 12, 12, 12)

        try:
            import segno
            from PySide6.QtSvgWidgets import QSvgWidget
            qr = segno.make(url, error="m")
            tmp = Path(__file__).parent.parent / "web" / "_qr.svg"
            qr.save(tmp, scale=10, border=0)
            svg = QSvgWidget(str(tmp))
            svg.setFixedSize(236, 236)
            hl.addWidget(svg)
        except Exception:
            tip = QLabel("未安装 segno\n用下面地址打开")
            tip.setAlignment(Qt.AlignCenter)
            tip.setStyleSheet("color:#666;")
            hl.addWidget(tip)

        body.addWidget(holder)

        right = QVBoxLayout()
        right.setSpacing(8)
        hint = QLabel("手机连同一个 WiFi，浏览器打开：")
        hint.setObjectName("sub")
        hint.setWordWrap(True)
        right.addWidget(hint)
        url_lbl = QLabel(url)
        url_lbl.setWordWrap(True)
        url_lbl.setStyleSheet(
            "font-family: Consolas; font-size: 15px; color: #38D39F;"
            "background:#101820;border:1px solid #22453A;border-radius:8px;padding:10px;"
        )
        right.addWidget(url_lbl)
        right.addWidget(QLabel("扫码后可直接：起停计时、翻 PPT 页、切讲者、加减时"))
        right.addStretch(1)

        copy = QPushButton("复制地址")
        copy.clicked.connect(lambda: self._copy(url))
        right.addWidget(copy, 0, Qt.AlignLeft)

        body.addLayout(right, 1)
        lay.addLayout(body)
        self.resize(640, 340)

    def _copy(self, text: str) -> None:
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(text)


class AgendaBar(QWidget):
    """全场议程进度条：每位讲者一段，宽度按配额比例，一眼看出整场走到哪。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(58)
        self.speakers: list[Speaker] = []
        self.quotas: list[float] = []
        self.index = 0
        self.elapsed = 0.0

    def set_data(self, speakers: list[Speaker], index: int, elapsed: float,
                 quotas: list[float] | None = None) -> None:
        self.speakers = speakers
        self.quotas = list(quotas) if quotas else [max(120.0, s.minutes * 60.0)
                                                  for s in speakers]
        self.index = index
        self.elapsed = elapsed
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.speakers:
            p.setPen(QColor("#5F6A7A"))
            p.drawText(self.rect(), Qt.AlignCenter, "还没有讲者，左侧添加后这里会显示全场进度")
            p.end()
            return

        quotas = [max(120.0, q) for q in self.quotas[: len(self.speakers)]]
        while len(quotas) < len(self.speakers):
            quotas.append(120.0)
        total = sum(quotas)
        w, h, y = self.width(), 14.0, 2.0
        gap = 3.0
        x = 0.0

        level = warn_level(sum(quotas) - sum(quotas[: self.index]) - self.elapsed,
                           quotas[self.index] if self.index < len(quotas) else 0)

        for i, q in enumerate(quotas):
            seg = w * q / total
            bar_w = max(seg - gap, 3.0)
            rect = QRectF(x, y, bar_w, h)
            path = QPainterPath()
            path.addRoundedRect(rect, 4, 4)

            if i < self.index or (i < len(self.speakers) and self.speakers[i].done):
                p.fillPath(path, QColor("#2E6B57"))
            elif i == self.index:
                p.fillPath(path, QColor("#1C242E"))
                ratio = max(0.0, min(1.0, self.elapsed / q)) if q else 0.0
                if ratio > 0:
                    inner = QPainterPath()
                    inner.addRoundedRect(
                        QRectF(x, y, max(bar_w * ratio, 4.0), h), 4, 4)
                    p.fillPath(inner, QColor({
                        "ok": "#38D39F", "warn": "#FFC24B",
                        "danger": "#FF6B5E", "over": "#FF4D42",
                    }[level]))
                p.setPen(QPen(QColor("#4A5768"), 1))
                p.drawPath(path)
            else:
                p.fillPath(path, QColor("#1D242E"))
            x += seg

        used = sum(s.actual for s in self.speakers[: self.index]) + self.elapsed
        p.setPen(QColor("#7E8899"))
        f = QFont("Microsoft YaHei UI", 9)
        p.setFont(f)
        p.drawText(QRectF(0, h + 10, w, 20), Qt.AlignLeft,
                   f"全场已用 {fmt(used)}　/　总 {fmt(total)}　·　{len(self.speakers)} 位讲者")
        p.end()


class ControlWindow(QMainWindow):
    mutated = Signal()                  # 讲者数据或状态被用户改动，要求全局刷新
    settings_requested = Signal()       # 打开设置窗口
    update_requested = Signal()         # 主窗口检查软件更新
    duration_changed = Signal(float)     # 改了「本场时长」（分钟）
    client_command = Signal(str, str, float)
    client_window = Signal(str, dict)  # 客户端 ID、操作、分钟数
    selected_client_changed = Signal()
    topmost_changed = Signal(bool)

    def __init__(self, engine: TimerEngine) -> None:
        super().__init__()
        self.engine = engine
        self._dur_ready = False
        # 破坏性操作（删讲者 / 重置本场）留一次撤销机会
        self._undo: dict | None = None
        self._undo_at = 0.0
        self._undo_label = ""
        self.setWindowTitle(f"PPT 计时主持台 v{paths.APP_VERSION} · cgagi.cn")
        self.resize(1060, 660)
        self.setStyleSheet(QSS)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        outer.addWidget(self._build_header())

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self._build_left())
        split.addWidget(self._build_right())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([352, 690])
        outer.addWidget(split, 1)

        outer.addWidget(self._build_footer())
        self._bind_shortcuts()
        self.reload_list()

    # ------------------------------------------------------------ 头部

    def _build_header(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("panel")
        bar.setFixedHeight(58)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 8, 14, 8)
        lay.setSpacing(10)

        title = QLabel("PPT 计时主持台")
        title.setObjectName("h1")
        lay.addWidget(title)
        copyright_label = QLabel(f"作者 cgagi.cn  ·  版本号 v{paths.APP_VERSION}")
        copyright_label.setObjectName("sub")
        copyright_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        copyright_label.setToolTip(f"作者 cgagi.cn · 版本号 v{paths.APP_VERSION}")
        lay.addWidget(copyright_label)

        self.pill = QLabel("PPT 未连接")
        self.pill.setStyleSheet(
            "background:#1B2029;border:1px solid #2C3545;border-radius:11px;"
            "padding:3px 10px;color:#8B96A7;font-size:12px;"
        )
        lay.addWidget(self.pill)
        lay.addStretch(1)

        self.lbl_url = QLabel("遥控服务启动中…")
        self.lbl_url.setObjectName("sub")
        lay.addWidget(self.lbl_url)

        self.btn_topmost = QPushButton("置顶：关")
        self.btn_topmost.setObjectName("mini")
        self.btn_topmost.setCheckable(True)
        self.btn_topmost.setToolTip("让后台主持台窗口保持在其他普通窗口上方")
        self.btn_topmost.toggled.connect(self._toggle_topmost)
        lay.addWidget(self.btn_topmost)

        btn_update = QPushButton("检查更新")
        btn_update.setObjectName("mini")
        btn_update.setToolTip("查看软件版本、更新说明和下载入口")
        btn_update.clicked.connect(self.update_requested.emit)
        lay.addWidget(btn_update)

        btn_set = QPushButton("设置")
        btn_set.setObjectName("mini")
        btn_set.clicked.connect(self.settings_requested.emit)
        lay.addWidget(btn_set)

        btn_qr = QPushButton("手机遥控")
        btn_qr.setObjectName("mini")
        btn_qr.clicked.connect(self._show_qr)
        lay.addWidget(btn_qr)

        return bar

    def set_always_on_top(self, enabled: bool) -> None:
        self.btn_topmost.blockSignals(True)
        self.btn_topmost.setChecked(enabled)
        self.btn_topmost.setText("置顶：开" if enabled else "置顶：关")
        self.btn_topmost.blockSignals(False)
        was_visible = self.isVisible()
        was_minimized = self.isMinimized()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        if was_visible and not was_minimized:
            # Qt 切换原生窗口 flag 会暂时隐藏窗口；仅 show() 在 Windows 上可能恢复为最小化。
            self.showNormal()
            self.raise_()
            self.activateWindow()
        elif was_visible:
            self.showMinimized()

    def _toggle_topmost(self, enabled: bool) -> None:
        self.set_always_on_top(enabled)
        self.topmost_changed.emit(enabled)

    def _build_left(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMinimumWidth(330)
        panel.setMaximumWidth(420)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel("讲者清单")
        t.setObjectName("h1")
        head.addWidget(t)
        head.addStretch(1)
        self.lbl_count = QLabel("0 位")
        self.lbl_count.setObjectName("sub")
        head.addWidget(self.lbl_count)
        self.btn_manage = QPushButton("展开管理")
        self.btn_manage.setObjectName("mini")
        self.btn_manage.setToolTip("在独立窗口里看全部讲者：改姓名、课题、配额，调整顺序")
        self.btn_manage.clicked.connect(self.open_speaker_manager)
        head.addWidget(self.btn_manage)
        lay.addLayout(head)

        self.list = QListWidget()
        self.list.setStyleSheet("QListWidget::item{min-height:34px;}")
        self.list.itemDoubleClicked.connect(self._jump_from_list)
        lay.addWidget(self.list, 1)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self.in_name = QLineEdit()
        self.in_name.setPlaceholderText("姓名")
        self.in_name.setFixedWidth(76)
        self.in_title = QLineEdit()
        self.in_title.setPlaceholderText("课题 / 主题")
        self.in_min = QSpinBox()
        self.in_min.setRange(0, 600)
        self.in_min.setValue(0)              # 0 = 跟随本场时长，绝大多数人不用填
        self.in_min.setSpecialValueText("跟随本场")
        self.in_min.setSuffix(" 分")
        self.in_min.setToolTip("留 0 = 跟随本场时长；只有这一位要特殊时长才填")
        self.in_min.setFixedWidth(112)
        add_row.addWidget(self.in_name)
        add_row.addWidget(self.in_title, 1)
        add_row.addWidget(self.in_min)
        lay.addLayout(add_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        add = QPushButton("添加")
        add.setObjectName("primary")
        add.clicked.connect(self._add_speaker)
        btn_row.addWidget(add)

        up = QPushButton("↑")
        up.setObjectName("mini")
        up.setFixedWidth(36)
        up.clicked.connect(lambda: self._move(-1))
        dn = QPushButton("↓")
        dn.setObjectName("mini")
        dn.setFixedWidth(36)
        dn.clicked.connect(lambda: self._move(1))
        rm = QPushButton("删除")
        rm.setObjectName("mini")
        rm.clicked.connect(self._remove_speaker)
        btn_row.addWidget(up)
        btn_row.addWidget(dn)
        btn_row.addStretch(1)
        btn_row.addWidget(rm)
        lay.addLayout(btn_row)

        imp = QPushButton("从文本批量导入")
        imp.setObjectName("mini")
        imp.clicked.connect(self._bulk_import)
        lay.addWidget(imp)

        lay.addSpacing(8)
        conn = QHBoxLayout()
        ct = QLabel("已连接客户端")
        ct.setObjectName("h1")
        conn.addWidget(ct)
        conn.addStretch(1)
        self.lbl_conn = QLabel("无")
        self.lbl_conn.setObjectName("sub")
        conn.addWidget(self.lbl_conn)
        lay.addLayout(conn)

        self.lbl_clients = QLabel("还没有客户端连进来\n启动「演讲端」或打开手机遥控页，这里会显示它的 IP")
        self.lbl_clients.setWordWrap(True)
        self.lbl_clients.setMaximumHeight(48)
        self.lbl_clients.setToolTip("完整在线名单可在下方演讲端列表及网页后台查看")
        self.lbl_clients.setStyleSheet("color:#6F7A8A;font-size:11.5px;line-height:1.55;")
        lay.addWidget(self.lbl_clients)
        self.client_list = QListWidget()
        self.client_list.setMaximumHeight(155)
        self.client_list.currentItemChanged.connect(self._select_client)
        lay.addWidget(self.client_list)
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("计时控制"))
        self.client_mode = QComboBox()
        self.client_mode.addItem("跟随 PPT 放映", "ppt")
        self.client_mode.addItem("后台手动控制", "manual")
        self.client_mode.setToolTip("跟随 PPT：放映自动开始、退出自动暂停；后台手动：PPT 只上报页数，不改计时状态")
        self.client_mode.currentIndexChanged.connect(self._change_client_mode)
        mode_row.addWidget(self.client_mode, 1)
        lay.addLayout(mode_row)
        client_controls = QHBoxLayout()
        self.client_minutes = QSpinBox()
        self.client_minutes.setRange(0, 600)
        self.client_minutes.setSpecialValueText("跟随本场")
        self.client_minutes.setSuffix(" 分")
        self.client_minutes.setToolTip("单端计时与本场共用时长；请使用右侧本场时长修改")
        self.client_minutes.setVisible(False)
        self._client_buttons = []
        for label, command in (("开始", "start"), ("暂停", "pause"), ("重置", "reset")):
            button = QPushButton(label)
            button.setObjectName("mini")
            button.clicked.connect(lambda _checked=False, cmd=command: self._client_action(cmd))
            client_controls.addWidget(button)
            self._client_buttons.append(button)
        self.btn_window = QPushButton("调整窗口…")
        self.btn_window.setObjectName("mini")
        self.btn_window.setToolTip("远程设置演讲端的窗口大小、位置和所在显示器")
        self.btn_window.clicked.connect(self._open_window_dialog)
        client_controls.addWidget(self.btn_window)
        self._client_buttons.append(self.btn_window)
        lay.addLayout(client_controls)
        client_hint = QLabel("仅连接 1 个演讲端；此处与右侧共用本场计时，开始/暂停/重置效果相同")
        client_hint.setObjectName("sub")
        client_hint.setWordWrap(True)
        lay.addWidget(client_hint)
        self._client_rows: dict[str, dict] = {}
        self._select_client(None)
        return panel

    def _build_right(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(28, 22, 28, 22)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.lbl_speaker = QLabel("未选择讲者")
        self.lbl_speaker.setObjectName("speakerName")
        top.addWidget(self.lbl_speaker)
        top.addStretch(1)
        self.lbl_page = QLabel("")
        self.lbl_page.setObjectName("kpi")
        self.lbl_page.setStyleSheet("color:#8B96A7;")
        top.addWidget(self.lbl_page)
        lay.addLayout(top)

        self.lbl_time = QLabel("00:00")
        self.lbl_time.setObjectName("bigTime")
        self.lbl_time.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(self.lbl_time)

        self.lbl_meta = QLabel("")
        self.lbl_meta.setObjectName("sub")
        lay.addWidget(self.lbl_meta)
        self.lbl_page_stats = QLabel("PPT 页数：暂无")
        self.lbl_page_stats.setObjectName("sub")
        self.lbl_page_stats.setStyleSheet("color:#9FC3D2;font-size:12px;")
        lay.addWidget(self.lbl_page_stats)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background:#232B38;")
        lay.addWidget(line)
        lay.addSpacing(6)

        # 全场就一个时长口径：改这里，所有没单独设时长的讲者立刻跟着变。
        dur = QHBoxLayout()
        dur.setSpacing(8)
        dlbl = QLabel("本场时长")
        dlbl.setObjectName("sub")
        dur.addWidget(dlbl)
        self.sp_duration = QSpinBox()
        self.sp_duration.setRange(1, 600)
        self.sp_duration.setSuffix(" 分钟")
        self.sp_duration.setFixedWidth(108)
        self.sp_duration.setKeyboardTracking(False)   # 打字时不要每敲一下就发一次
        self.sp_duration.valueChanged.connect(self._on_duration)
        dur.addWidget(self.sp_duration)
        hint = QLabel("全场通用 · 改完立即生效")
        hint.setObjectName("sub")
        dur.addWidget(hint)
        dur.addStretch(1)
        lay.addLayout(dur)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        self.btn_start = QPushButton("开始")
        self.btn_start.setObjectName("primary")
        self.btn_start.setMinimumHeight(42)
        self.btn_start.clicked.connect(self._toggle)
        ctrl.addWidget(self.btn_start, 2)

        prev = QPushButton("上一位")
        prev.setMinimumHeight(42)
        prev.clicked.connect(self._prev)
        ctrl.addWidget(prev, 1)

        nxt = QPushButton("下一位")
        nxt.setMinimumHeight(42)
        nxt.clicked.connect(self._next)
        ctrl.addWidget(nxt, 1)
        lay.addLayout(ctrl)

        reset_row = QHBoxLayout()
        reset_row.addStretch(1)
        reset = QPushButton("重置本场")
        reset.setObjectName("danger")
        reset.setMinimumHeight(34)
        reset.clicked.connect(self._reset)
        reset_row.addWidget(reset)
        lay.addLayout(reset_row)

        lay.addSpacing(12)

        kpi = QHBoxLayout()
        kpi.setSpacing(10)
        kpi.addWidget(self._kpi("全场剩余", "agenda", "00:00"))
        kpi.addWidget(self._kpi("已用", "elapsed", "00:00"))
        kpi.addWidget(self._kpi("配额", "quota", "00:00"))
        kpi.addWidget(self._kpi("下一位", "next", "—"))
        lay.addLayout(kpi)

        lay.addSpacing(14)
        head = QLabel("全场议程")
        head.setObjectName("sub")
        lay.addWidget(head)
        self.agenda = AgendaBar()
        lay.addWidget(self.agenda)

        lay.addStretch(1)

        tip = QLabel("空格 起/停　←→ 切讲者　双击列表跳转")

        tip.setObjectName("sub")
        lay.addWidget(tip)
        return panel

    def _kpi(self, title: str, key: str, value: str) -> QWidget:
        box = QFrame()
        box.setObjectName("kpiBox")
        box.setStyleSheet(
            "QFrame#kpiBox{background:#10151C;border:1px solid #232B38;border-radius:10px;}"
        )
        v = QVBoxLayout(box)
        v.setContentsMargins(12, 8, 12, 9)
        v.setSpacing(2)
        t = QLabel(title)
        t.setObjectName("sub")
        val = QLabel(value)
        val.setObjectName("kpi")
        v.addWidget(t)
        v.addWidget(val)
        setattr(self, f"kpi_{key}", val)
        return box

    def _build_footer(self) -> QWidget:
        bar = QFrame()
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(2, 0, 2, 0)
        self.lbl_status = QLabel("就绪")
        self.lbl_status.setObjectName("sub")
        lay.addWidget(self.lbl_status)
        lay.addStretch(1)
        self.btn_undo = QPushButton("撤销")
        self.btn_undo.setObjectName("mini")
        self.btn_undo.setToolTip("撤回刚才的删除 / 重置（30 秒内有效）")
        self.btn_undo.clicked.connect(self._do_undo)
        self.btn_undo.setVisible(False)
        lay.addWidget(self.btn_undo)
        export = QPushButton("导出用时报账")
        export.setObjectName("mini")
        export.clicked.connect(self._export)
        self.btn_export = export
        lay.addWidget(export)
        return bar

    # ------------------------------------------------------------ 撤销

    def _push_undo(self, label: str) -> None:
        """动手之前留个快照 —— 现场手滑删错人不能没法救。"""
        self._undo = {
            "speakers": [
                Speaker(s.name, s.title, s.minutes, s.actual, s.done)
                for s in self.engine.speakers
            ],
            "index": self.engine.index,
            "elapsed": self.engine.elapsed,
            "running": self.engine.running,
            "warn": self.engine._warn_fired,
            "end": self.engine._end_fired,
        }
        self._undo_label = label
        self._undo_at = time.monotonic()
        self.btn_undo.setText(f"撤销{label}")
        self.btn_undo.setVisible(True)

    def _clear_undo(self) -> None:
        self._undo = None
        self._undo_label = ""
        self._undo_at = 0.0
        btn = getattr(self, "btn_undo", None)
        if btn is not None:
            btn.setVisible(False)

    def _do_undo(self) -> None:
        snap = self._undo
        if not snap:
            return
        label = self._undo_label or "上一步"
        self.engine.speakers = snap["speakers"]
        self.engine.index = snap["index"]
        self.engine.elapsed = snap["elapsed"]
        self.engine.running = snap["running"]
        self.engine._warn_fired = snap["warn"]
        self.engine._end_fired = snap["end"]
        self._clear_undo()
        self.reload_list()
        self.mutated.emit()
        self.lbl_status.setText(f"已撤销{label}")

    def _expire_undo(self) -> None:
        if self._undo and time.monotonic() - self._undo_at > 30.0:
            self._clear_undo()

    # ------------------------------------------------------------ 快捷键

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key_Space), self, self._toggle)
        QShortcut(QKeySequence(Qt.Key_Right), self, self._next)
        QShortcut(QKeySequence(Qt.Key_Left), self, self._prev)
        QShortcut(QKeySequence("Ctrl+R"), self, self._reset)

    # ------------------------------------------------------------ 列表

    def reload_list(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for i, sp in enumerate(self.engine.speakers):
            mark = "✓ " if sp.done else f"{i + 1:02d} "
            title = f"  ·  {sp.title}" if sp.title else ""
            # 当前讲者按真实优先级（可能命中文件名时长表），其他按本场时长兜底
            q = self.engine.quota if i == self.engine.index else self.engine.quota_of(sp)
            src = "单独" if sp.minutes > 0 else "本场"
            text = f"{mark}{sp.name}{title}\n     配额 {fmt(q)}（{src}）"
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, i)
            if sp.done:
                item.setForeground(QBrush(QColor("#76808F")))
            self.list.addItem(item)
        if 0 <= self.engine.index < self.list.count():
            self.list.setCurrentRow(self.engine.index)
        self.list.blockSignals(False)
        self.lbl_count.setText(f"{len(self.engine.speakers)} 位")

    def open_speaker_manager(self) -> None:
        from ui.speaker_dialog import SpeakerDialog

        dialog = SpeakerDialog(self, self.engine)
        dialog.changed.connect(self._after_manager_change)
        dialog.exec()
        self._after_manager_change()

    def _after_manager_change(self) -> None:
        self.reload_list()
        self.mutated.emit()

    def _jump_from_list(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.UserRole)
        self.engine.go(int(idx))
        self.mutated.emit()

    def _add_speaker(self) -> None:
        name = self.in_name.text().strip()
        if not name:
            self.in_name.setFocus()
            return
        self.engine.speakers.append(
            Speaker(name=name, title=self.in_title.text().strip(), minutes=float(self.in_min.value()))
        )
        self.in_name.clear()
        self.in_title.clear()
        self.in_name.setFocus()
        if len(self.engine.speakers) == 1:
            self.engine.index = 0
        self.reload_list()
        self.mutated.emit()

    def _remove_speaker(self) -> None:
        idx = self.list.currentRow()
        if idx < 0:
            return
        who = self.engine.speakers[idx].name
        if not confirm(
            self, "删除讲者",
            f"确定把「{who}」从清单里删掉吗？\n（30 秒内可以点「撤销删除」恢复）",
            ok_text="删除", cancel_text="保留", danger=True,
        ):
            return
        self._push_undo("删除")
        self.engine.speakers.pop(idx)
        self.engine.index = min(self.engine.index, max(0, len(self.engine.speakers) - 1))
        self.engine.elapsed = 0.0
        self.reload_list()
        self.mutated.emit()
        self.lbl_status.setText(f"已删除「{who}」，30 秒内可撤销")

    def _move(self, delta: int) -> None:
        idx = self.list.currentRow()
        new = idx + delta
        if idx < 0 or not (0 <= new < len(self.engine.speakers)):
            return
        sp = self.engine.speakers
        sp[idx], sp[new] = sp[new], sp[idx]
        if self.engine.index == idx:
            self.engine.index = new
        elif self.engine.index == new:
            self.engine.index = idx
        self.reload_list()
        self.list.setCurrentRow(new)
        self.mutated.emit()

    def _bulk_import(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("批量导入")
        dlg.setStyleSheet(QSS + "QDialog{background:#0E1015;}")
        dlg.resize(460, 380)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("每行一位。可直接从 Excel 复制粘贴，也支持 姓名 | 主题 | 分钟；分钟留空 = 跟随本场时长"))
        editor = QTextEdit()
        editor.setPlaceholderText("张主任 | 子宫内膜异位症诊治\n李医生 | 病例讨论\n王护士长 | 护理要点 | 10")
        v.addWidget(editor, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(dlg.reject)
        ok = QPushButton("导入")
        ok.setObjectName("primary")
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)

        def do_import() -> None:
            from core.timer_engine import parse_speakers

            parsed = parse_speakers(editor.toPlainText())
            self.engine.speakers.extend(parsed)
            if parsed and self.engine.index >= len(self.engine.speakers):
                self.engine.index = 0
            self.reload_list()
            self.mutated.emit()
            self.lbl_status.setText(f"导入 {len(parsed)} 位讲者")
            dlg.accept()

        ok.clicked.connect(do_import)
        dlg.exec()

    # ------------------------------------------------------------ 操作

    def _toggle(self) -> None:
        self.engine.toggle()
        self.mutated.emit()

    def _next(self) -> None:
        self.engine.next_speaker()
        self.reload_list()
        self.mutated.emit()

    def _prev(self) -> None:
        self.engine.prev_speaker()
        self.reload_list()
        self.mutated.emit()

    def _adjust(self, seconds: float) -> None:
        self.engine.adjust(seconds)
        self.reload_list()
        self.mutated.emit()

    def _reset(self) -> None:
        if not confirm(
            self, "重置本场",
            "确定把当前讲者的计时清零吗？\n（30 秒内可以点「撤销重置」恢复）",
            ok_text="清零", cancel_text="不清零", danger=True,
        ):
            return
        self._push_undo("重置")
        self.engine.reset_current(hard=True)
        self.mutated.emit()
        self.lbl_status.setText("已重置本场计时，30 秒内可撤销")

    def _on_duration(self, value: int) -> None:
        if self._dur_ready and value > 0:
            self.duration_changed.emit(float(value))

    def set_duration(self, minutes: float, notify: bool = False) -> None:
        """把本场时长回填到输入框（外部改设置时用）。"""
        self._dur_ready = False
        self.sp_duration.setValue(max(1, int(round(float(minutes or 0)))))
        self._dur_ready = True
        if notify:
            self.duration_changed.emit(float(self.sp_duration.value()))

    def _selected_client_id(self) -> str:
        item = self.client_list.currentItem()
        return str(item.data(Qt.UserRole) or "") if item else ""

    def _select_client(self, item, _previous=None) -> None:
        ident = self._selected_client_id()
        self.client_mode.setEnabled(bool(ident))
        self.client_mode.setToolTip(
            "跟随 PPT：放映自动开始、退出自动暂停；后台手动：PPT 只上报页数，不改计时状态"
            if ident else "先在左侧选中一台已连接的演讲端，才能切换它的计时控制方式"
        )
        self.client_mode.blockSignals(True)
        mode = self._client_rows.get(ident, {}).get("mode", "ppt")
        self.client_mode.setCurrentIndex(1 if mode == "manual" else 0)
        self.client_mode.blockSignals(False)
        for button in self._client_buttons:
            button.setEnabled(bool(ident))
        if self.sender() is self.client_list:
            self.selected_client_changed.emit()

    def _change_client_mode(self, _index: int) -> None:
        ident = self._selected_client_id()
        if ident:
            self.client_command.emit(ident, "mode", 1.0 if self.client_mode.currentData() == "manual" else 0.0)

    def _open_window_dialog(self) -> None:
        ident = self._selected_client_id()
        if not ident:
            return
        from ui.remote_window_dialog import RemoteWindowDialog

        row = self._client_rows.get(ident, {})
        dialog = RemoteWindowDialog(self, str(row.get("win_label") or ""),
                                    list(row.get("win_pos") or []))
        dialog.applied.connect(lambda spec: self.client_window.emit(ident, spec))
        dialog.exec()

    def _client_action(self, command: str) -> None:
        ident = self._selected_client_id()
        if ident:
            self.client_command.emit(ident, command, 0.0)

    def set_clients(self, rows: list[dict]) -> None:
        """在线客户端；只允许一个演讲端，遥控/网页可并存。"""
        displays = [r for r in rows if r.get("role") == "display"]
        self.lbl_conn.setText(f"{len(rows)} 个" if rows else "无")
        self.lbl_clients.setText(
            "\n".join(
                f"{r.get('role_label') or ('演讲端' if r.get('role') == 'display' else r.get('role', '客户端'))}"
                f" {r.get('name') or ''} · {r.get('ip') or '未知 IP'}"
                for r in rows[:2]
            ) if rows else
            "还没有客户端连进来\n启动「演讲端」或打开手机遥控页，这里会显示它的 IP"
        )
        if len(rows) > 2:
            self.lbl_clients.setText(self.lbl_clients.text() + f"\n另有 {len(rows) - 2} 个客户端")
        previous = self._selected_client_id()
        self._client_rows = {(r.get("id") or r.get("ip", "")): r for r in displays}
        self.client_list.blockSignals(True)
        self.client_list.clear()
        selected = -1
        for i, r in enumerate(displays):
            ident = r.get("id") or r.get("ip", "")
            remaining = r.get("remaining_text", "--:--")
            status = "运行" if r.get("running") else "暂停"
            mode = "手动" if r.get("mode") == "manual" else "PPT"
            size_text = r.get("win_label") or ""
            suffix = f"  {size_text}" if size_text else ""
            item = QListWidgetItem(
                f"{r.get('name') or '演讲端'}  ·  {r['ip']}  ·  {remaining}  {status}  [{mode}]{suffix}"
            )
            item.setData(Qt.UserRole, ident)
            self.client_list.addItem(item)
            if ident == previous:
                selected = i
        if selected >= 0:
            self.client_list.setCurrentRow(selected)
        elif displays:
            # 只有一台演讲端时默认选中，否则控制项全灰，看着像坏了
            self.client_list.setCurrentRow(0)
        self.client_list.blockSignals(False)
        self._select_client(self.client_list.currentItem())
        if previous != self._selected_client_id():
            self.selected_client_changed.emit()

    def _show_qr(self) -> None:
        url = getattr(self, "_url", "")
        if not url:
            notice(self, "手机遥控", "遥控服务还没启动，请稍后再试。")
            return
        QRDialog(url, self).exec()

    def apply_license_limits(self, trial: bool) -> None:
        """试用版：不能导出用时报账。"""
        self._trial = trial
        self.btn_export.setEnabled(not trial)
        self.btn_export.setToolTip(
            "试用版不支持导出用时报账，激活正式授权后可用" if trial else "导出每位讲者的实际用时"
        )

    def _export(self) -> None:
        if getattr(self, "_trial", False):
            notice(self, "试用版限制", "试用版不支持导出用时报账。\n激活正式授权后即可导出。", kind="warn")
            return
        default = str(Path.home() / "Desktop" / "会议用时统计.txt")
        path, _ = QFileDialog.getSaveFileName(self, "导出用时报账", default, "文本文件 (*.txt)")
        if not path:
            return
        try:
            Path(path).write_text(self.engine.report(), encoding="utf-8-sig")
            self.lbl_status.setText(f"已导出：{path}")
        except Exception as exc:              # noqa: BLE001
            notice(self, "导出失败", str(exc), kind="error")

    # ------------------------------------------------------------ 刷新

    def set_url(self, url: str, ok: bool) -> None:
        self._url = url
        self.lbl_url.setText(f"遥控  {url}" if ok else "遥控服务未启动")

    def update_view(self, s: dict) -> None:
        self._expire_undo()
        selected_row = self._client_rows.get(self._selected_client_id())
        # 单后台单演讲端：选中与否都使用同一全场引擎。
        timer = s
        self.lbl_speaker.setText(
            (selected_row.get("name") or selected_row.get("ip") or "演讲端") + " · 本场同步计时"
            if selected_row else s.get("name") or "未选择讲者"
        )

        src = timer.get("quota_source") or ""
        quota_bit = f"配额 {fmt(timer['quota'])}" + (f"（{src}）" if src else "")
        if selected_row:
            status = "运行中" if timer.get("running") else "已暂停"
            self.lbl_meta.setText(f"{quota_bit}　·　已用 {timer['elapsed_text']}　·　{status}")
        elif s.get("title"):
            self.lbl_meta.setText(
                f"{s['title']}　·　{quota_bit}　·　已用 {s['elapsed_text']}"
            )
        else:
            fname = s.get("ppt_file") or ""
            extra = f"　·　{fname}" if fname and not s.get("count") else ""
            self.lbl_meta.setText(f"{quota_bit}　·　已用 {s['elapsed_text']}{extra}")

        time_text = timer.get("display_text", timer["remaining_text"])
        if timer is s and timer.get("count_up"):
            time_text = fmt(timer.get("elapsed", 0))
        level = timer.get("level", "ok")
        color = {"ok": "#EFF4FA", "warn": "#FFC24B", "danger": "#FF6B5E", "over": "#FF4D42"}[level]
        self.lbl_time.setText(time_text)
        if (not timer.get("count_up") and timer.get("remaining", 0) <= -1.0) or (
            timer.get("count_up") and timer.get("elapsed", 0) > timer.get("quota", 0) > 0
        ):
            self.lbl_time.setStyleSheet(
                "font-family:'Bahnschrift';font-size:62px;font-weight:600;"
                "color:#FFF4CE;background:#B41420;border-radius:10px;padding-left:12px;"
            )
        else:
            self.lbl_time.setStyleSheet(
                f"font-family:'Bahnschrift';font-size:62px;font-weight:600;color:{color};"
                "background:transparent;padding-left:0px;"
            )

        page, total = s.get("page") or 0, s.get("page_total") or 0
        if total:
            shown_page = max(0, min(int(page), int(total)))
            self.lbl_page.setText(f"P{page} / {total}" if page else f"共 {total} 页")
            self.lbl_page_stats.setText(
                f"PPT 总页数 {total}　·　已演讲 {shown_page} 页　·　剩余 {total - shown_page} 页"
                if page else f"PPT 总页数 {total}　·　尚未开始放映"
            )
        elif s.get("presenting"):
            self.lbl_page.setText("放映中")
            self.lbl_page_stats.setText("PPT 页数：读取中")
        else:
            self.lbl_page.setText("")
            self.lbl_page_stats.setText("PPT 页数：暂无")

        self.btn_start.setText("暂停" if s.get("running") else "开始")

        self.kpi_agenda.setText(s.get("agenda_text", "00:00"))
        self.kpi_elapsed.setText(s.get("elapsed_text", "00:00"))
        self.kpi_quota.setText(fmt(s.get("quota") or 0))
        nxt = s.get("next_name") or "—"
        self.kpi_next.setText(nxt)

        self.agenda.set_data(self.engine.speakers, self.engine.index,
                             self.engine.elapsed, self.engine.agenda_quotas())

        # PPT 状态药丸
        if s.get("presenting"):
            src = s.get("source") or "PPT"
            self.pill.setText(f"● {src} 放映中")
            self.pill.setStyleSheet(
                "background:#12241E;border:1px solid #24503F;border-radius:11px;"
                "padding:3px 10px;color:#4BDDA9;font-size:12px;"
            )
        else:
            self.pill.setText("○ 未在放映")
            self.pill.setStyleSheet(
                "background:#1B2029;border:1px solid #2C3545;border-radius:11px;"
                "padding:3px 10px;color:#8B96A7;font-size:12px;"
            )

        # 列表高亮当前讲者
        if self.list.currentRow() != self.engine.index:
            self.list.blockSignals(True)
            self.list.setCurrentRow(self.engine.index)
            self.list.blockSignals(False)
