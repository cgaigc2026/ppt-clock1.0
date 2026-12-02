"""单机版的显示设置：背景色、文字色、透明度。

联机时这些由主持台统一下发，本机改不了；只有单机版（没连上主持台）
才允许自己调，现场灯光不同、投影偏色时很有用。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QHBoxLayout, QLabel, QPushButton, QSlider,
    QVBoxLayout, QWidget,
)

QSS = """
QDialog { background:#0E1015; }
QLabel { color:#C6D2E1; font:12px "Microsoft YaHei UI"; }
QLabel#value { color:#8FA1B7; }
QPushButton {
    color:#D8E2EE; background:#222D3C; border:1px solid #33465B; border-radius:7px;
    padding:7px 14px; font:12px "Microsoft YaHei UI";
}
QPushButton:hover { background:#2C3A4C; }
QPushButton#swatch { border-radius:7px; min-width:64px; }
QPushButton#primary { color:#06231A; background:#38D39F; border:0; font-weight:700; }
QSlider::groove:horizontal { height:4px; background:#2A3546; border-radius:2px; }
QSlider::handle:horizontal {
    width:14px; margin:-6px 0; border-radius:7px; background:#38D39F;
}
"""


class SoloStyleDialog(QDialog):
    """改动即时预览，关掉就记住。"""

    changed = Signal(dict)

    def __init__(self, parent, style: dict) -> None:
        super().__init__(parent)
        self.setWindowTitle("显示设置")
        self.setStyleSheet(QSS)
        self.setModal(False)
        self.resize(380, 240)
        self._style = {
            "fg": style.get("fg") or "#F2F5F9",
            "bg": style.get("bg") or "#0E1117",
            "opacity": float(style.get("opacity") or 0.88),
        }

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        hint = QLabel("仅单机版可调；连上主持台后由主持台统一控制。")
        hint.setObjectName("value")
        root.addWidget(hint)

        root.addLayout(self._color_row("倒计时文字颜色", "fg"))
        root.addLayout(self._color_row("背景颜色", "bg"))

        opacity_row = QHBoxLayout()
        opacity_row.setSpacing(10)
        opacity_row.addWidget(QLabel("不透明度"))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(30, 100)
        self.slider.setValue(int(round(self._style["opacity"] * 100)))
        self.slider.valueChanged.connect(self._on_opacity)
        opacity_row.addWidget(self.slider, 1)
        self.lbl_opacity = QLabel(f"{self.slider.value()}%")
        self.lbl_opacity.setObjectName("value")
        self.lbl_opacity.setFixedWidth(42)
        opacity_row.addWidget(self.lbl_opacity)
        root.addLayout(opacity_row)

        root.addStretch(1)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        reset = QPushButton("恢复默认")
        reset.clicked.connect(self._reset)
        buttons.addWidget(reset)
        buttons.addStretch(1)
        close = QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        root.addLayout(buttons)

    def _color_row(self, label: str, key: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(QLabel(label))
        row.addStretch(1)
        swatch = QPushButton()
        swatch.setObjectName("swatch")
        swatch.setFixedSize(64, 26)
        self._paint_swatch(swatch, self._style[key])
        swatch.clicked.connect(lambda: self._pick(key, swatch))
        row.addWidget(swatch)
        return row

    def _paint_swatch(self, button: QPushButton, color: str) -> None:
        button.setStyleSheet(
            f"QPushButton#swatch{{background:{color};border:1px solid #4A5A70;border-radius:7px;}}"
        )
        button.setToolTip(color.upper())

    def _pick(self, key: str, button: QPushButton) -> None:
        color = QColorDialog.getColor(QColor(self._style[key]), self, "选择颜色")
        if not color.isValid():
            return
        self._style[key] = color.name()
        self._paint_swatch(button, self._style[key])
        self._emit()

    def _on_opacity(self, value: int) -> None:
        self.lbl_opacity.setText(f"{value}%")
        self._style["opacity"] = value / 100.0
        self._emit()

    def _reset(self) -> None:
        self._style = {"fg": "#F2F5F9", "bg": "#0E1117", "opacity": 0.88}
        self.slider.setValue(88)
        for child in self.findChildren(QPushButton):
            if child.objectName() == "swatch":
                index = self.findChildren(QPushButton).index(child)
                self._paint_swatch(child, self._style["fg"] if index == 0 else self._style["bg"])
        self._emit()

    def _emit(self) -> None:
        self.changed.emit(dict(self._style))

    def style_values(self) -> dict:
        return dict(self._style)
