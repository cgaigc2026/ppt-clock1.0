"""主持台远程调整演讲端窗口：尺寸、位置、放在哪块屏。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QSpinBox, QVBoxLayout,
)

QSS = """
QDialog { background:#0E1015; }
QLabel { color:#C6D2E1; font:12px "Microsoft YaHei UI"; }
QLabel#hint { color:#7C8998; }
QPushButton {
    color:#D8E2EE; background:#222D3C; border:1px solid #33465B; border-radius:7px;
    padding:6px 12px; font:12px "Microsoft YaHei UI";
}
QPushButton:hover { background:#2C3A4C; }
QPushButton#primary { color:#06231A; background:#38D39F; border:0; font-weight:700; }
QPushButton#spot { min-width:52px; min-height:34px; padding:0; font-size:14px; }
QSpinBox, QComboBox {
    color:#EFF4FA; background:#1B232E; border:1px solid #33465B; border-radius:6px;
    padding:3px 6px; font:12px "Microsoft YaHei UI";
}
"""

PRESETS = [("小 170×82", 170, 82), ("中 322×127", 322, 127),
           ("大 620×244", 620, 244), ("特大 900×354", 900, 354)]

SPOTS = [("tl", "↖"), ("t", "↑"), ("tr", "↗"),
         ("l", "←"), ("c", "·"), ("r", "→"),
         ("bl", "↙"), ("b", "↓"), ("br", "↘")]


class RemoteWindowDialog(QDialog):
    """选尺寸和落点，点应用就下发到演讲端。"""

    applied = Signal(dict)

    def __init__(self, parent, current: str = "", position: list | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("调整演讲端窗口")
        self.setStyleSheet(QSS)
        self.setModal(True)
        self.setFixedWidth(430)
        # 默认不预选九宫格：坐标才是精确依据，点格子才改用它
        self._spot = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        hint = QLabel(f"当前演讲端窗口：{current or '未知'}。调整会立即生效。")
        hint.setObjectName("hint")
        root.addWidget(hint)

        size_row = QHBoxLayout()
        size_row.setSpacing(6)
        size_row.addWidget(QLabel("尺寸"))
        self.spin_w = QSpinBox()
        self.spin_w.setRange(170, 1920)
        self.spin_w.setValue(170)
        self.spin_h = QSpinBox()
        self.spin_h.setRange(82, 1080)
        self.spin_h.setValue(82)
        if current and "×" in current:
            try:
                w, h = current.split("×")
                self.spin_w.setValue(max(170, int(w)))
                self.spin_h.setValue(max(82, int(h)))
            except ValueError:
                pass
        size_row.addWidget(self.spin_w)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.spin_h)
        size_row.addStretch(1)
        root.addLayout(size_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        self._presets: list[tuple[QPushButton, int, int]] = []
        for label, w, h in PRESETS:
            button = QPushButton(label)
            button.clicked.connect(lambda _c=False, ww=w, hh=h: self._use_preset(ww, hh))
            preset_row.addWidget(button)
            self._presets.append((button, w, h))
        root.addLayout(preset_row)

        root.addWidget(QLabel("位置"))
        grid = QGridLayout()
        grid.setSpacing(6)
        self._spot_buttons: dict[str, QPushButton] = {}
        for i, (code, glyph) in enumerate(SPOTS):
            button = QPushButton(glyph)
            button.setObjectName("spot")
            button.clicked.connect(lambda _c=False, key=code: self._pick_spot(key))
            grid.addWidget(button, i // 3, i % 3)
            self._spot_buttons[code] = button
        root.addLayout(grid)

        fine = QHBoxLayout()
        fine.setSpacing(6)
        fine.addWidget(QLabel("精确位置"))
        self.spin_x = QSpinBox()
        self.spin_x.setRange(-10000, 10000)
        self.spin_y = QSpinBox()
        self.spin_y.setRange(-10000, 10000)
        if position and len(position) == 2:
            self.spin_x.setValue(int(position[0]))
            self.spin_y.setValue(int(position[1]))
        self.spin_x.valueChanged.connect(self._manual_moved)
        self.spin_y.valueChanged.connect(self._manual_moved)
        fine.addWidget(QLabel("X"))
        fine.addWidget(self.spin_x)
        fine.addWidget(QLabel("Y"))
        fine.addWidget(self.spin_y)
        self.spin_step = QSpinBox()
        self.spin_step.setRange(1, 200)
        self.spin_step.setValue(10)
        self.spin_step.setSuffix(" px")
        self.spin_step.setFixedWidth(84)
        self.spin_step.setToolTip("每点一次微调移动多少像素")
        fine.addWidget(self.spin_step)
        root.addLayout(fine)

        nudge = QHBoxLayout()
        nudge.setSpacing(6)
        nudge.addWidget(QLabel("微调"))
        for text, dx, dy in (("←", -1, 0), ("→", 1, 0), ("↑", 0, -1), ("↓", 0, 1)):
            button = QPushButton(text)
            button.setFixedWidth(46)
            button.clicked.connect(lambda _c=False, a=dx, b=dy: self._nudge(a, b))
            nudge.addWidget(button)
        nudge.addStretch(1)
        root.addLayout(nudge)

        screen_row = QHBoxLayout()
        screen_row.setSpacing(8)
        screen_row.addWidget(QLabel("放到显示器"))
        self.combo_screen = QComboBox()
        for i, screen in enumerate(QGuiApplication.screens()):
            self.combo_screen.addItem(
                f"第 {i + 1} 块  {screen.geometry().width()}×{screen.geometry().height()}", i)
        screen_row.addWidget(self.combo_screen, 1)
        root.addLayout(screen_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("关闭")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        apply = QPushButton("应用到演讲端")
        apply.setObjectName("primary")
        apply.clicked.connect(self._apply)
        buttons.addWidget(apply)
        root.addLayout(buttons)

        if not position:
            hint_unknown = QLabel("还没拿到演讲端位置，可直接微调或填写坐标")
            hint_unknown.setObjectName("hint")
            root.insertWidget(1, hint_unknown)

        # 宽高一变就重新判定命中哪个预设
        self.spin_w.valueChanged.connect(self._sync_presets)
        self.spin_h.valueChanged.connect(self._sync_presets)
        self._sync_presets()

    def _use_preset(self, width: int, height: int) -> None:
        self.spin_w.setValue(width)
        self.spin_h.setValue(height)
        self._sync_presets()

    def _sync_presets(self) -> None:
        """当前宽高命中某个预设就把它标出来，避免"点了没反应"的错觉。"""
        current = (self.spin_w.value(), self.spin_h.value())
        for button, width, height in self._presets:
            if (width, height) == current:
                button.setStyleSheet(
                    "background:#1F3A52;border:1px solid #38D39F;color:#EFF4FA;font-weight:700;")
            else:
                button.setStyleSheet("")

    def _pick_spot(self, code: str) -> None:
        self._spot = code
        for key, button in self._spot_buttons.items():
            if key == code:
                button.setStyleSheet("background:#1F3A52;border:1px solid #38D39F;")
            else:
                button.setStyleSheet("")

    def _nudge(self, dx: int, dy: int) -> None:
        step = int(self.spin_step.value())
        self.spin_x.setValue(self.spin_x.value() + dx * step)
        self.spin_y.setValue(self.spin_y.value() + dy * step)
        self._require_coords = True

    def _manual_moved(self) -> None:
        # 手动改过坐标就以坐标为准，不再套九宫格
        self._spot = ""
        for button in self._spot_buttons.values():
            button.setStyleSheet("")

    def _apply(self) -> None:
        spec = {
            "w": int(self.spin_w.value()),
            "h": int(self.spin_h.value()),
            "pos": self._spot,
            "screen": int(self.combo_screen.currentData() if self.combo_screen.count() else -1),
        }
        if not self._spot:
            spec["x"] = int(self.spin_x.value())
            spec["y"] = int(self.spin_y.value())
        self.applied.emit(spec)
