"""设置窗口 —— 照 FlyClock 那三块来：时长 / 控制 / 外观。

改完点「保存并关闭」才落盘；如果中途取消，全部丢弃（用副本编辑）。
"""

from __future__ import annotations

import copy
import hashlib
import secrets
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QSpinBox, QCheckBox, QRadioButton, QComboBox, QLineEdit, QSlider,
    QTableWidget, QTableWidgetItem, QHeaderView, QGroupBox, QColorDialog,
    QFileDialog, QMessageBox, QWidget, QAbstractItemView, QButtonGroup,
)

from core.settings import Settings, END_ACTIONS, FONT_CHOICES
from core import sound

QSS = """
QDialog{background:#0E1015;}
QWidget{color:#E6EBF2;font-family:"Microsoft YaHei UI";font-size:12px;}
QGroupBox{
    border:1px solid #232B38;border-radius:10px;margin-top:14px;padding:14px 12px 12px 12px;
    font-weight:700;
}
QGroupBox::title{subcontrol-origin:margin;left:12px;padding:0 6px;color:#9AA6B8;}
QLabel#hint{color:#7E8899;font-size:11px;}
QPushButton{background:#1D242F;border:1px solid #2C3545;border-radius:7px;padding:6px 12px;}
QPushButton:hover{background:#26303D;}
QPushButton#primary{background:#38D39F;border-color:#38D39F;color:#06231A;font-weight:700;}
QPushButton#swatch{border-radius:6px;border:1px solid #3A465A;padding:0;}
QLineEdit,QSpinBox,QComboBox{
    background:#10151C;border:1px solid #2A3341;border-radius:7px;padding:5px 8px;
}
QTableWidget{
    background:#10151C;border:1px solid #232B38;border-radius:8px;
    gridline-color:#1E2632;selection-background-color:#1F3A33;
}
QHeaderView::section{
    background:#161C25;border:none;border-bottom:1px solid #232B38;
    padding:6px;color:#8B96A7;font-weight:600;
}
QRadioButton,QCheckBox{spacing:6px;}
QSlider::groove:horizontal{height:4px;background:#222A36;border-radius:2px;}
QSlider::handle:horizontal{width:14px;margin:-6px 0;border-radius:7px;background:#38D39F;}
"""


class TimeSpin(QWidget):
    """时:分:秒 三格输入，对标 FlyClock 的 00时20分00秒。"""

    changed = Signal()

    def __init__(self, seconds: float = 0, allow_zero: bool = True) -> None:
        super().__init__()
        self._allow_zero = allow_zero
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self.h = QSpinBox()
        self.h.setRange(0, 23)
        self.h.setSuffix(" 时")
        self.h.setFixedWidth(92)
        self.m = QSpinBox()
        self.m.setRange(0, 59)
        self.m.setSuffix(" 分")
        self.m.setFixedWidth(92)
        self.s = QSpinBox()
        self.s.setRange(0, 59)
        self.s.setSuffix(" 秒")
        self.s.setFixedWidth(92)

        for w in (self.h, self.m, self.s):
            lay.addWidget(w)
            w.valueChanged.connect(self._emit)
        lay.addStretch(1)
        self.set_seconds(seconds)

    def _emit(self) -> None:
        self.changed.emit()

    def seconds(self) -> float:
        return self.h.value() * 3600 + self.m.value() * 60 + self.s.value()

    def set_seconds(self, value: float) -> None:
        value = max(0, int(round(value)))
        for w in (self.h, self.m, self.s):
            w.blockSignals(True)
        self.h.setValue(value // 3600)
        self.m.setValue((value % 3600) // 60)
        self.s.setValue(value % 60)
        for w in (self.h, self.m, self.s):
            w.blockSignals(False)


class SoundRow(QWidget):
    """复选框 + 路径 + 浏览 + 试听。"""

    def __init__(self, label: str, enabled: bool, path: str) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.check = QCheckBox(label)
        self.check.setChecked(enabled)
        self.edit = QLineEdit(path)
        self.edit.setPlaceholderText("选择 wav / mp3 文件")
        btn = QPushButton("浏览")
        btn.clicked.connect(self._browse)
        test = QPushButton("试听")
        test.clicked.connect(self._test)
        lay.addWidget(self.check)
        lay.addWidget(self.edit, 1)
        lay.addWidget(btn)
        lay.addWidget(test)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择提示音", str(Path.home()), "音频 (*.wav *.mp3 *.wma);;所有文件 (*)"
        )
        if path:
            self.edit.setText(path)
            self.check.setChecked(True)

    def _test(self) -> None:
        path = self.edit.text().strip()
        if path and sound.play(path):
            return
        if path:
            QMessageBox.information(self, "试听", "这个文件放不了，检查格式（常见是 wav / mp3）")
        else:
            sound.beep()

    def values(self) -> tuple[bool, str]:
        return self.check.isChecked(), self.edit.text().strip()


class ColorButton(QPushButton):
    def __init__(self, color: str) -> None:
        super().__init__()
        self.setObjectName("swatch")
        self.setFixedSize(64, 26)
        self.setColor(color)
        self.clicked.connect(self._pick)

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self._color), self, "选择颜色")
        if c.isValid():
            self.setColor(c.name())

    def setColor(self, color: str) -> None:
        self._color = color
        self.setText(color.upper())
        self.setStyleSheet(
            f"background:{color};border:1px solid #3A465A;border-radius:6px;"
            f"color:{'#111' if QColor(color).lightness() > 140 else '#fff'};font-size:10px;"
        )

    def color(self) -> str:
        return self._color


class SettingsDialog(QDialog):
    # 注意：这里带的是"改好的那份数据"。
    # 对话框编辑的是 deepcopy，如果只发一个无参信号，外层拿去存的还是原来那份没变的对象，
    # 表现就是点完「保存并关闭」什么都不生效。
    saved = Signal(object)
    follow_all = Signal()         # 把所有讲者的单独时长清掉，全体跟随本场时长

    def __init__(self, current: Settings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setStyleSheet(QSS)
        self.resize(760, 820)
        self.settings = copy.deepcopy(current)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        root.addWidget(self._build_duration())
        root.addWidget(self._build_control())
        root.addWidget(self._build_appearance())

        foot = QHBoxLayout()
        reset = QPushButton("恢复默认")
        reset.clicked.connect(self._reset)
        foot.addWidget(reset)
        foot.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("保存并关闭")
        ok.setObjectName("primary")
        ok.clicked.connect(self._save)
        foot.addWidget(cancel)
        foot.addWidget(ok)
        root.addLayout(foot)

        self._load_values()

    # ------------------------------------------------------------ 时长

    def _build_duration(self) -> QWidget:
        box = QGroupBox("时长设置")
        lay = QVBoxLayout(box)
        lay.setSpacing(8)

        row = QHBoxLayout()
        row.addWidget(QLabel("本场统一时长"))
        self.sp_default = TimeSpin(int(self.settings.default_minutes * 60))
        row.addWidget(self.sp_default, 1)
        self.btn_apply_all = QPushButton("全部改为跟随本场")
        self.btn_apply_all.setToolTip("把讲者清单里单独设过的时长全部清掉，统一按本场时长计")
        self.btn_apply_all.clicked.connect(self.follow_all.emit)
        row.addWidget(self.btn_apply_all)
        lay.addLayout(row)

        tip0 = QLabel(
            "全场只用这一个时长：不管谁在讲，都按它计时。"
            "个别讲者要特殊时长，才在主持台讲者清单里单独填分钟数。"
        )
        tip0.setObjectName("hint")
        tip0.setWordWrap(True)
        lay.addWidget(tip0)

        tip = QLabel("独立文件计时时长（按 PPT 文件名匹配，命中后优先于本场时长）")
        tip.setObjectName("hint")
        lay.addWidget(tip)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["PPT / PDF 文件名", "计时时长（分钟）"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 140)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setFixedHeight(150)
        self.table.doubleClicked.connect(self._edit_row)
        lay.addWidget(self.table)

        btns = QHBoxLayout()
        for text, fn in (("增加", self._add_row), ("修改", self._edit_row),
                         ("删除", self._del_row)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            btns.addWidget(b)
        btns.addStretch(1)
        lay.addLayout(btns)
        return box

    def _add_row(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择课件", str(Path.home()),
            "课件 (*.pptx *.ppt *.pdf);;所有文件 (*)",
        )
        if not path:
            return
        name = Path(path).stem
        minutes = self.sp_default.seconds() / 60 or 20
        self.settings.set_file_duration(name, minutes)
        self._refresh_table()

    def _edit_row(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self.settings.file_durations):
            return
        item = self.settings.file_durations[row]
        dlg = _MinutesDialog(Path(item["name"]).name, float(item.get("minutes", 20)), self)
        if dlg.exec():
            self.settings.set_file_duration(item["name"], dlg.minutes())
            self._refresh_table()

    def _del_row(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self.settings.file_durations):
            self.settings.drop_file_duration(self.settings.file_durations[row]["name"])
            self._refresh_table()

    def _refresh_table(self) -> None:
        rows = self.settings.file_durations
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            self.table.setItem(i, 0, QTableWidgetItem(str(row["name"])))
            m = QTableWidgetItem(f"{float(row['minutes']):g}")
            m.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, 1, m)

    # ------------------------------------------------------------ 控制

    def _build_control(self) -> QWidget:
        box = QGroupBox("控制设置")
        lay = QVBoxLayout(box)
        lay.setSpacing(8)

        mode = QHBoxLayout()
        mode.addWidget(QLabel("计时方式"))
        self.rb_down = QRadioButton("倒计时")
        self.rb_up = QRadioButton("正计时")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_down)
        grp.addButton(self.rb_up)
        mode.addWidget(self.rb_down)
        mode.addWidget(self.rb_up)
        mode.addSpacing(20)
        self.chk_pause = QCheckBox("允许手动暂停及重置计时")
        mode.addWidget(self.chk_pause)
        mode.addSpacing(14)
        self.chk_auto = QCheckBox("PPT 一放映就自动开始")
        mode.addWidget(self.chk_auto)
        mode.addSpacing(14)
        self.chk_auto_pause = QCheckBox("PPT 退出全屏就自动暂停")
        self.chk_auto_pause.setToolTip("放映被关掉（退出全屏）后计时自动暂停；再放映自动接着走")
        mode.addWidget(self.chk_auto_pause)
        mode.addStretch(1)
        lay.addLayout(mode)

        self.sound_warn = SoundRow("计时结束前", False, "")
        self.sp_warn = TimeSpin(120)
        row1 = QHBoxLayout()
        row1.addWidget(self.sound_warn, 1)
        lay.addLayout(row1)

        row1b = QHBoxLayout()
        row1b.addWidget(QLabel("提前量"))
        row1b.addWidget(self.sp_warn, 1)
        lay.addLayout(row1b)

        ends = QHBoxLayout()
        ends.addWidget(QLabel("计时结束后"))
        self.end_group = QButtonGroup(self)
        self.end_radios: dict[str, QRadioButton] = {}
        for key, label in END_ACTIONS.items():
            rb = QRadioButton(label)
            self.end_group.addButton(rb)
            self.end_radios[key] = rb
            ends.addWidget(rb)
        ends.addStretch(1)
        lay.addLayout(ends)

        self.sound_end = SoundRow("计时结束提示音", False, "")
        lay.addWidget(self.sound_end)

        security = QHBoxLayout()
        security.addWidget(QLabel("演讲端管理口令"))
        self.display_exit_code = QLineEdit()
        self.display_exit_code.setEchoMode(QLineEdit.Password)
        self.display_exit_code.setPlaceholderText("留空表示保持原口令；至少 6 位")
        security.addWidget(self.display_exit_code, 1)
        lay.addLayout(security)
        tip = QLabel("退出或最小化演讲端需输入此口令；首次使用请先设置。请勿填写客户离线授权码。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        return box

    # ------------------------------------------------------------ 外观

    def _build_appearance(self) -> QWidget:
        box = QGroupBox("外观设置")
        lay = QVBoxLayout(box)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.addWidget(QLabel("字体"))
        self.cb_font = QComboBox()
        self.cb_font.addItems(FONT_CHOICES)
        self.cb_font.setFixedWidth(180)
        top.addWidget(self.cb_font)

        top.addSpacing(16)
        top.addWidget(QLabel("字号"))
        self.btn_smaller = QPushButton("－")
        self.btn_smaller.setFixedWidth(34)
        self.btn_bigger = QPushButton("＋")
        self.btn_bigger.setFixedWidth(34)
        self.lbl_scale = QLabel("100%")
        self.lbl_scale.setFixedWidth(46)
        self.lbl_scale.setAlignment(Qt.AlignCenter)
        self.btn_smaller.clicked.connect(lambda: self._bump_scale(-0.1))
        self.btn_bigger.clicked.connect(lambda: self._bump_scale(0.1))
        top.addWidget(self.btn_smaller)
        top.addWidget(self.lbl_scale)
        top.addWidget(self.btn_bigger)
        top.addStretch(1)
        lay.addLayout(top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.addWidget(QLabel(""), 0, 0)
        head1 = QLabel("字体色")
        head2 = QLabel("背景色")
        head1.setObjectName("hint")
        head2.setObjectName("hint")
        grid.addWidget(head1, 0, 1)
        grid.addWidget(head2, 0, 2)
        grid.addWidget(QLabel("正常"), 1, 0)
        self.c_normal_fg = ColorButton(self.settings.fg_normal)
        self.c_normal_bg = ColorButton(self.settings.bg_normal)
        grid.addWidget(self.c_normal_fg, 1, 1)
        grid.addWidget(self.c_normal_bg, 1, 2)
        grid.addWidget(QLabel("警示"), 2, 0)
        self.c_warn_fg = ColorButton(self.settings.fg_warn)
        self.c_warn_bg = ColorButton(self.settings.bg_warn)
        grid.addWidget(self.c_warn_fg, 2, 1)
        grid.addWidget(self.c_warn_bg, 2, 2)
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("超时前缀符号"))
        self.edit_prefix = QLineEdit()
        self.edit_prefix.setFixedWidth(90)
        self.edit_prefix.setMaxLength(6)
        bottom.addWidget(self.edit_prefix)
        bottom.addSpacing(20)
        bottom.addWidget(QLabel("窗口不透明度"))
        self.sl_opacity = QSlider(Qt.Horizontal)
        self.sl_opacity.setRange(15, 100)
        self.sl_opacity.setFixedWidth(160)
        self.lbl_opacity = QLabel("88%")
        self.lbl_opacity.setFixedWidth(44)
        self.sl_opacity.valueChanged.connect(
            lambda v: self.lbl_opacity.setText(f"{v}%")
        )
        bottom.addWidget(self.sl_opacity)
        bottom.addWidget(self.lbl_opacity)
        bottom.addStretch(1)
        lay.addLayout(bottom)

        show = QHBoxLayout()
        self.chk_show_name = QCheckBox("显示讲者")
        self.chk_show_page = QCheckBox("显示页码")
        self.chk_show_next = QCheckBox("显示下一位")
        for c in (self.chk_show_name, self.chk_show_page, self.chk_show_next):
            show.addWidget(c)
        show.addStretch(1)
        lay.addLayout(show)
        return box

    def _bump_scale(self, delta: float) -> None:
        value = max(0.5, min(3.0, round(self.settings.scale + delta, 2)))
        self.settings.scale = value
        self.lbl_scale.setText(f"{int(value * 100)}%")

    # ------------------------------------------------------------ 读写

    def _load_values(self) -> None:
        s = self.settings
        self.sp_default.set_seconds(s.default_minutes * 60)
        self._refresh_table()

        self.rb_up.setChecked(s.count_up)
        self.rb_down.setChecked(not s.count_up)
        self.chk_pause.setChecked(s.allow_pause)
        self.chk_auto.setChecked(s.auto_start_on_show)
        self.chk_auto_pause.setChecked(getattr(s, "auto_pause_on_exit", True))

        self.sp_warn.set_seconds(s.warn_before)
        self.sound_warn.check.setChecked(s.warn_sound)
        self.sound_warn.edit.setText(s.warn_sound_path)
        self.sound_end.check.setChecked(s.end_sound)
        self.sound_end.edit.setText(s.end_sound_path)
        self.end_radios.get(s.end_action, self.end_radios["keep"]).setChecked(True)

        self.cb_font.setCurrentText(s.font_family)
        self.lbl_scale.setText(f"{int(s.scale * 100)}%")
        self.c_normal_fg.setColor(s.fg_normal)
        self.c_normal_bg.setColor(s.bg_normal)
        self.c_warn_fg.setColor(s.fg_warn)
        self.c_warn_bg.setColor(s.bg_warn)
        self.edit_prefix.setText(s.overtime_prefix)
        self.sl_opacity.setValue(int(s.opacity * 100))
        self.lbl_opacity.setText(f"{int(s.opacity * 100)}%")
        self.chk_show_name.setChecked(s.show_name)
        self.chk_show_page.setChecked(s.show_page)
        self.chk_show_next.setChecked(s.show_next)

    def _save(self) -> None:
        s = self.settings
        code = self.display_exit_code.text()
        if code and len(code) < 6:
            QMessageBox.warning(self, "管理口令太短", "演讲端管理口令至少 6 位。")
            return
        data = {
            "default_minutes": self.sp_default.seconds() / 60 or 20,
            "file_durations": s.file_durations,
            "count_up": self.rb_up.isChecked(),
            "allow_pause": self.chk_pause.isChecked(),
            "auto_start_on_show": self.chk_auto.isChecked(),
            "auto_pause_on_exit": self.chk_auto_pause.isChecked(),
            "warn_before": self.sp_warn.seconds(),
            "end_action": next(
                (k for k, rb in self.end_radios.items() if rb.isChecked()), "keep"
            ),
            "font_family": self.cb_font.currentText(),
            "scale": s.scale,
            "fg_normal": self.c_normal_fg.color(),
            "bg_normal": self.c_normal_bg.color(),
            "fg_warn": self.c_warn_fg.color(),
            "bg_warn": self.c_warn_bg.color(),
            "overtime_prefix": self.edit_prefix.text(),
            "opacity": self.sl_opacity.value() / 100.0,
            "show_name": self.chk_show_name.isChecked(),
            "show_page": self.chk_show_page.isChecked(),
            "show_next": self.chk_show_next.isChecked(),
        }
        ws, wp = self.sound_warn.values()
        data["warn_sound"] = ws
        data["warn_sound_path"] = wp
        es, ep = self.sound_end.values()
        data["end_sound"] = es
        data["end_sound_path"] = ep

        s.update(data)
        if code:
            salt = secrets.token_hex(16)
            s.display_exit_salt = salt
            s.display_exit_hash = hashlib.pbkdf2_hmac("sha256", code.encode("utf-8"),
                                                        bytes.fromhex(salt), 200_000).hex()
            data["display_exit_salt"] = s.display_exit_salt
            data["display_exit_hash"] = s.display_exit_hash
        self.accept()
        self.saved.emit(data)

    def _reset(self) -> None:
        if QMessageBox.question(self, "恢复默认", "所有设置恢复为初始值？") != QMessageBox.Yes:
            return
        previous_salt = self.settings.display_exit_salt
        previous_hash = self.settings.display_exit_hash
        self.settings = Settings()
        self.settings.display_exit_salt = previous_salt
        self.settings.display_exit_hash = previous_hash
        self.display_exit_code.clear()
        self._load_values()


class _MinutesDialog(QDialog):
    def __init__(self, name: str, minutes: float, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("计时时长")
        self.setStyleSheet(QSS)
        self.setFixedSize(340, 150)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"文件：{name}"))
        row = QHBoxLayout()
        self.spin = QSpinBox()
        self.spin.setRange(0, 600)
        self.spin.setValue(int(minutes))
        self.spin.setSuffix(" 分钟")
        row.addWidget(self.spin, 1)
        lay.addLayout(row)
        btns = QHBoxLayout()
        btns.addStretch(1)
        c = QPushButton("取消")
        c.clicked.connect(self.reject)
        o = QPushButton("确定")
        o.setObjectName("primary")
        o.clicked.connect(self.accept)
        btns.addWidget(c)
        btns.addWidget(o)
        lay.addLayout(btns)

    def minutes(self) -> float:
        return float(self.spin.value())
