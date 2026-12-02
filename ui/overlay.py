"""大屏悬浮计时窗（主持台本机预览用；专职投屏请用演讲端）。

渲染逻辑和演讲端一致：只吃 display_payload 那份数据，
颜色、字体、透明度、正倒计时都由服务端设置决定，不在界面里写死。

要盖住 PowerPoint 全屏放映，光靠 Qt 的置顶不够（放映窗口本身是 topmost，
谁最后 raise 谁在上面），所以每 800ms 用 SetWindowPos 重钉一次 HWND_TOPMOST。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QPoint, QTimer, QRectF
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QColor, QAction, QPainterPath
from PySide6.QtWidgets import (
    QWidget, QFrame, QLabel, QVBoxLayout, QHBoxLayout, QMenu,
)

from core.menu_util import popup_menu

try:
    import win32con
    import win32gui
    HAS_WIN32 = True
except Exception:
    HAS_WIN32 = False


def fmt_pair(seconds: float) -> str:
    total = int(seconds + 0.5)
    m, s = divmod(total, 60)
    return f"{m:02d}:{s:02d}"


class Bar(QWidget):
    """进度条：走完的部分实心，剩余半透明。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.ratio = 1.0
        self.color = QColor("#38D39F")
        self.setFixedHeight(8)

    def set(self, ratio: float, color: str) -> None:
        self.ratio = max(0.0, min(1.0, ratio))
        self.color = QColor(color)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.height() / 2.0
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, self.width(), self.height()), r, r)
        p.fillPath(path, QColor(255, 255, 255, 34))

        w = self.width() * self.ratio
        if w > 0.5:
            fill = QPainterPath()
            fill.addRoundedRect(QRectF(0, 0, max(w, self.height()), self.height()), r, r)
            p.fillPath(fill, self.color)
        p.end()


class Overlay(QWidget):
    def __init__(self) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowTitle("计时悬浮窗")

        self.scale = 1.0
        self.level = "ok"
        self._drag: QPoint | None = None
        self._pulse = 0
        self._has_data = False
        self._menu_open = False
        self._rev = -1
        self._family = "Bahnschrift"
        self._fg = "#F2F5F9"
        self._bg = "#0E1117"
        self._alpha = 0.86

        self.card = QFrame(self)
        self.card.setObjectName("card")

        self.lbl_name = QLabel("等待开始", self.card)
        self.lbl_name.setObjectName("name")
        self.lbl_page = QLabel("", self.card)
        self.lbl_page.setObjectName("page")
        self.lbl_page.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.lbl_time = QLabel("00:00", self.card)
        self.lbl_time.setObjectName("time")
        self.lbl_time.setAlignment(Qt.AlignCenter)

        self.bar = Bar(self.card)
        self.lbl_hint = QLabel("", self.card)
        self.lbl_hint.setObjectName("hint")
        self.lbl_hint.setAlignment(Qt.AlignCenter)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.lbl_name, 1)
        top.addWidget(self.lbl_page, 0)

        lay = QVBoxLayout(self.card)
        lay.setSpacing(4)
        lay.addLayout(top)
        lay.addWidget(self.lbl_time, 0)
        lay.addWidget(self.bar, 0)
        lay.addWidget(self.lbl_hint, 0)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.card)

        self._apply_scale()
        self._apply_style()
        self.move(60, 60)

        self._top_timer = QTimer(self)
        self._top_timer.timeout.connect(self._keep_top)
        self._top_timer.start(800)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.timeout.connect(self._on_pulse)
        self._pulse_timer.start(500)

    # ------------------------------------------------------------ 尺寸

    def _apply_scale(self) -> None:
        s = self.scale
        pad = int(22 * s)
        self.card.layout().setContentsMargins(pad, int(14 * s), pad, int(16 * s))
        self.lbl_time.setFont(QFont(self._family, int(58 * s), QFont.DemiBold))
        self.lbl_name.setFont(QFont("Microsoft YaHei UI", int(12 * s), QFont.DemiBold))
        self.lbl_page.setFont(QFont("Consolas", int(10 * s)))
        self.lbl_hint.setFont(QFont("Microsoft YaHei UI", int(10 * s)))
        self.bar.setFixedHeight(max(4, int(7 * s)))
        self.setMinimumWidth(int(380 * s))

        # 高度交给布局算，别写死 —— 字体/DPI 一变写死就会裁字
        self.card.layout().activate()
        hint_h = max(int(18 * s), self.lbl_hint.sizeHint().height())
        self.lbl_hint.setFixedHeight(hint_h)
        self.card.layout().activate()
        h = self.card.sizeHint().height()
        self.setFixedHeight(h)
        self.resize(int(380 * s), h)

    def _apply_style(self) -> None:
        c = QColor(self._bg)
        c.setAlphaF(max(0.0, min(1.0, self._alpha)))
        edge = QColor(self._fg)
        edge.setAlphaF(0.2)
        self.card.setStyleSheet(
            f"""
            QFrame#card {{
                background: rgba({c.red()},{c.green()},{c.blue()},{c.alpha()});
                border: 1px solid rgba({edge.red()},{edge.green()},{edge.blue()},70);
                border-radius: {int(16 * self.scale)}px;
            }}
            QLabel#name {{ color: {self._fg}; }}
            QLabel#page, QLabel#hint {{ color: {self._fg}; }}
            """
        )

    def _keep_top(self) -> None:
        if not HAS_WIN32 or not self.isVisible() or self._menu_open:
            return
        try:
            win32gui.SetWindowPos(
                int(self.winId()), win32con.HWND_TOPMOST, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
            )
        except Exception:
            pass

    # ------------------------------------------------------------ 数据

    def apply(self, p: dict) -> None:
        """吃 display_payload，全套照它渲染。"""
        self._has_data = True

        rev = int(p.get("settings_rev") or 0)
        self._fg = p.get("fg") or "#F2F5F9"
        self._bg = p.get("bg") or "#0E1117"
        self._alpha = float(p.get("opacity") or 0.86)

        if rev != self._rev:
            self._rev = rev
            self._family = p.get("font_family") or "Bahnschrift"
            self.set_scale(float(p.get("scale") or 1.0))
        self._apply_style()

        level = p.get("level", "ok")
        changed = level != self.level
        self.level = level

        name = p.get("name") or ""
        title = p.get("title") or ""
        full = ""
        if p.get("show_name", True):
            full = f"{name}" + (f"  ·  {title}" if title else "")
            if not name:
                full = "计时中"
        avail = max(80, self.width() - int(44 * self.scale) - int(70 * self.scale))
        fm = QFontMetrics(self.lbl_name.font())
        self.lbl_name.setText(fm.elidedText(full, Qt.ElideRight, avail) if full else "")
        self.lbl_name.setToolTip(full)

        self.lbl_time.setText(p.get("text", "00:00"))

        page = p.get("page") or 0
        total = p.get("page_total") or 0
        if p.get("show_page", True) and total:
            self.lbl_page.setText(f"{page}/{total}" if page else f"共{total}页")
        elif page:
            self.lbl_page.setText(f"P{page}")
        else:
            self.lbl_page.setText("")

        quota = float(p.get("quota") or 0)
        secs = float(p.get("seconds") or 0)
        if quota > 0:
            ratio = secs / quota
        else:
            ratio = 0.0
        self.bar.set(max(0.0, min(1.0, ratio)), self._fg)

        if secs < 0 and not p.get("count_up"):
            hint = f"已超时 {fmt_pair(-secs)}"
        else:
            nxt = p.get("next_name") or ""
            hint = f"下一位  {nxt}" if (nxt and p.get("show_next", True)) else ""
        self.lbl_hint.setText(hint)
        self.lbl_hint.setVisible(bool(hint))

        if changed or not p.get("running"):
            self._pulse = 0
        self.lbl_time.setStyleSheet(f"color: {self._fg};")
        if level == "over":
            self._on_pulse()

    def _on_pulse(self) -> None:
        if self.level != "over" or not self._has_data:
            return
        self._pulse = (self._pulse + 1) % 2
        c = QColor(self._fg)
        if self._pulse:
            c = c.lighter(118)
        else:
            c.setAlphaF(0.55)
        self.lbl_time.setStyleSheet(f"color: {c.name()};")

    # ------------------------------------------------------------ 交互

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            e.accept()

    def mouseReleaseEvent(self, e) -> None:
        self._drag = None

    def wheelEvent(self, e) -> None:
        step = 0.08 if e.angleDelta().y() > 0 else -0.08
        self.set_scale(max(0.6, min(2.4, self.scale + step)))
        e.accept()

    def set_scale(self, value: float) -> None:
        self.scale = value
        self._apply_scale()
        self._apply_style()

    def contextMenuEvent(self, e) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#1B2029;color:#DCE3EC;border:1px solid #2E3644;padding:6px;}"
            "QMenu::item{padding:6px 22px;border-radius:6px;}"
            "QMenu::item:selected{background:#2A3341;}"
        )
        for label, val in (("小", 0.75), ("中", 1.0), ("大", 1.35), ("特大", 1.8)):
            a = QAction(f"尺寸 · {label}", menu)
            a.triggered.connect(lambda _c=False, v=val: self.set_scale(v))
            menu.addAction(a)
        menu.addSeparator()
        a_reset = QAction("回到默认位置", menu)
        a_reset.triggered.connect(lambda: self.move(60, 60))
        menu.addAction(a_reset)
        a_hide = QAction("隐藏（托盘可恢复）", menu)
        a_hide.triggered.connect(self.hide)
        menu.addAction(a_hide)

        # 悬浮窗本身是 topmost，菜单不置顶就会被压在下面
        self._menu_open = True
        try:
            popup_menu(menu, e.globalPos())
        finally:
            self._menu_open = False
            self._keep_top()
