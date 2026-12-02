"""计时牌上的窗口内菜单。

为什么不用 QMenu：计时窗是「无边框 + 不激活 + 置顶」的工具窗（WS_EX_NOACTIVATE），
在它上面 exec() 一个原生 popup 时，popup 拿不到激活、建不出可点窗口——
实测右键事件到了、菜单窗口却根本没创建。改成窗口内的自绘面板：它是计时窗的
子控件，跟着置顶窗口一起显示，不受激活状态影响。
"""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

BAR_QSS = """
QWidget#quickMenu {
    background: rgba(20, 26, 35, 246);
    border: 1px solid #33465B;
    border-radius: 10px;
}
QLabel#quickTitle { color:#7C8998; font:11px "Microsoft YaHei UI"; padding:2px 8px; }
QPushButton {
    color:#DCE3EC; background:transparent; border:0; border-radius:6px;
    padding:6px 12px; text-align:left; font:12px "Microsoft YaHei UI";
}
QPushButton:hover { background:#2A3341; }
QPushButton:disabled { color:#5A6779; }
"""


class QuickMenu(QWidget):
    """在计时窗内部弹出的小面板菜单。"""

    picked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        # 独立置顶小窗：计时牌只有 170×82 时放不下十几项，做成子控件会被裁掉；
        # 它又不抢焦点（WindowDoesNotAcceptFocus），所以弹出来不会打断放映。
        super().__init__(None)
        self.setWindowFlags(
            Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setObjectName("quickMenu")
        self.setStyleSheet(BAR_QSS)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(6, 6, 6, 6)
        self._layout.setSpacing(2)
        self._shown_at = 0.0
        self.hide()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def eventFilter(self, watched, event):   # noqa: N802
        """点别处或按 Esc 就收起（菜单不抢焦点，只能靠全局事件判）。"""
        if self.isVisible():
            if event.type() == QEvent.MouseButtonPress:
                try:
                    pos = event.globalPosition().toPoint()
                except AttributeError:
                    pos = QPoint(-9999, -9999)
                if not self.geometry().contains(pos):
                    self.hide()
            elif event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.hide()
        return False

    def clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def add_title(self, text: str) -> None:
        label = QLabel(text)
        label.setObjectName("quickTitle")
        self._layout.addWidget(label)

    def add_item(self, key: str, text: str, enabled: bool = True) -> None:
        button = QPushButton(text)
        button.setEnabled(enabled)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _c=False, k=key: self._choose(k))
        self._layout.addWidget(button)

    def _choose(self, key: str) -> None:
        # 右键"抬起"那一下常被送进刚弹出的菜单，250ms 内的点击一律忽略，
        # 否则会出现"点右键直接把窗口切成全屏"这种事。
        if time.monotonic() - self._shown_at < 0.25:
            return
        self.hide()
        self.picked.emit(key)

    def popup_beside(self, anchor) -> None:
        """贴着计时牌弹出：优先右侧，其次左侧，最后才上下——不会压住它。"""
        self.adjustSize()
        width = max(190, self.sizeHint().width())
        height = self.sizeHint().height()
        self.resize(width, height)

        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None

        x = anchor.right() + 8
        y = anchor.top()
        if area is not None and x + width > area.right():
            left_x = anchor.left() - 8 - width
            if left_x >= area.left():
                x = left_x
            else:
                x = max(area.left(), min(anchor.left(), area.right() - width))
                y = anchor.bottom() + 8
                if y + height > area.bottom():
                    y = max(area.top(), anchor.top() - 8 - height)
        if area is not None:
            y = max(area.top(), min(y, max(area.top(), area.bottom() - height)))
        self.move(x, y)
        self.show()
        self._shown_at = time.monotonic()
        from core.menu_util import force_topmost

        force_topmost(self)

    def popup(self, global_point: QPoint) -> None:
        """在屏幕坐标处弹出，超出屏幕时自动收回。"""
        self.adjustSize()
        width = max(180, self.sizeHint().width())
        height = self.sizeHint().height()
        self.resize(width, height)
        screen = self.screen()
        area = screen.availableGeometry() if screen is not None else None
        x, y = global_point.x(), global_point.y()
        if area is not None:
            if x + width > area.right():
                x = area.right() - width
            if y + height > area.bottom():
                y = area.bottom() - height
            x = max(area.left(), x)
            y = max(area.top(), y)
        self.move(x, y)
        self.show()
        self._shown_at = time.monotonic()
        self.raise_()
        from core.menu_util import force_topmost

        force_topmost(self)
