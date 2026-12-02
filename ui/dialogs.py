"""统一风格的应用内弹窗。

原生 QMessageBox 在 Windows 上会跟随系统主题：白底、浅灰正文、英文
Yes/No，和深色主界面严重不搭，文字对比度也不够。这里用自绘卡片统一
外观与措辞，后台和演讲端共用。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QPoint
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

QSS = """
QDialog { background:#141922; border:1px solid #2A3546; border-radius:14px; }
QLabel#dlgTitle { color:#EFF4FA; background:transparent; font:700 15px "Microsoft YaHei UI"; }
QLabel#dlgBody { color:#C6D2E1; background:transparent; font:13px "Microsoft YaHei UI"; }
QLabel#dlgMeta { color:#93A3B7; background:transparent; font:12px "Microsoft YaHei UI"; }
QPushButton#ok {
    color:#06231A; background:#38D39F; border:0; border-radius:8px;
    padding:8px 22px; font:700 13px "Microsoft YaHei UI";
}
QPushButton#ok:hover { background:#48E2AF; }
QPushButton#danger {
    color:#FFFFFF; background:#C8323F; border:0; border-radius:8px;
    padding:8px 22px; font:700 13px "Microsoft YaHei UI";
}
QPushButton#danger:hover { background:#DA3C4A; }
QPushButton#ghost {
    color:#D8E2EE; background:#222D3C; border:1px solid #33465B;
    border-radius:8px; padding:8px 18px; font:13px "Microsoft YaHei UI";
}
QPushButton#ghost:hover { background:#2C3A4C; }
QPushButton#close {
    color:#8C9CB0; background:transparent; border:0; font:16px "Microsoft YaHei UI";
    padding:0 4px;
}
QPushButton#close:hover { color:#EFF4FA; }
"""

_KIND_STYLE = {
    "info": ("#2F80ED", "i"),
    "warn": ("#D08A16", "!"),
    "error": ("#C8323F", "!"),
    "ok": ("#38D39F", "✓"),
}


def _parent_is_topmost(parent) -> bool:
    if not isinstance(parent, QWidget):
        return False
    window = parent.window()
    return bool(window.windowFlags() & Qt.WindowStaysOnTopHint)


def center_dialog(dialog: QDialog) -> None:
    """居中到父窗口；没有父窗口就居中到主屏。"""
    parent = dialog.parent()
    if isinstance(parent, QWidget):
        geo = parent.window().frameGeometry()
    else:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
    dialog.move(geo.center().x() - dialog.width() // 2,
                geo.center().y() - dialog.height() // 2)
    # 父窗口在屏幕外（例如投影仪已拔掉）时，弹窗也跟着跑到外面，
    # 用户只看到任务栏里一个空白缩略图。这里兜底拉回主屏。
    from PySide6.QtCore import QRect
    from ui.display_window import rect_on_any_screen, centered_on_primary

    rect = QRect(dialog.pos(), dialog.size())
    if not rect_on_any_screen(rect, threshold=0.35):
        dialog.move(centered_on_primary(rect).topLeft())


class CardDialog(QDialog):
    """深色卡片式弹窗。按钮用 add_button() 逐个加，点击后记住编号。"""

    def __init__(self, parent=None, *, title: str = "", text: str = "",
                 meta: str = "", kind: str = "info") -> None:
        super().__init__(parent if isinstance(parent, QWidget) else None)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setWindowTitle(title or "提示")
        if _parent_is_topmost(parent):
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setStyleSheet(QSS)
        self.setMinimumWidth(420)
        self.setMaximumWidth(560)
        self._chosen = -1
        self._drag_from: QPoint | None = None
        self._buttons: list[QPushButton] = []
        self._title_text = title

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        color, glyph = _KIND_STYLE.get(kind, _KIND_STYLE["info"])
        badge = QLabel(glyph)
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(26, 26)
        badge.setStyleSheet(
            f"color:#FFFFFF; background:{color}; border-radius:13px;"
            "font:700 14px 'Microsoft YaHei UI';"
        )
        head.addWidget(badge)
        label = QLabel(title)
        label.setObjectName("dlgTitle")
        head.addWidget(label)
        head.addStretch(1)
        close = QPushButton("✕")
        close.setObjectName("close")
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(self.reject)
        head.addWidget(close)
        root.addLayout(head)
        self._head = head

        body = QLabel(text)
        body.setObjectName("dlgBody")
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(body)

        if meta:
            extra = QLabel(meta)
            extra.setObjectName("dlgMeta")
            extra.setWordWrap(True)
            root.addWidget(extra)

        self._row = QHBoxLayout()
        self._row.setSpacing(10)
        self._row.addStretch(1)
        root.addLayout(self._row)
        self._body = body
        self._meta = extra if meta else None

    def add_input(self, password: bool = False, value: str = "",
                  placeholder: str = "") -> QLineEdit:
        field = QLineEdit(value)
        field.setEchoMode(QLineEdit.Password if password else QLineEdit.Normal)
        if placeholder:
            field.setPlaceholderText(placeholder)
        field.setStyleSheet(
            "background:#1B232E;border:1px solid #33465B;border-radius:8px;"
            "color:#EFF4FA;padding:10px 12px;font:13px 'Microsoft YaHei UI';"
        )
        layout = self.layout()
        if layout is not None:
            layout.insertWidget(layout.count() - 1, field)
        self._field = field
        return field

    def add_button(self, text: str, style: str = "ghost", default: bool = False) -> int:
        button = QPushButton(text)
        button.setObjectName(style)
        button.setCursor(Qt.PointingHandCursor)
        index = len(self._buttons)
        button.clicked.connect(lambda _=False, i=index: self._pick(i))
        self._row.addWidget(button)
        self._buttons.append(button)
        if default:
            button.setDefault(True)
            button.setFocus()
        return index

    def _pick(self, index: int) -> None:
        self._chosen = index
        self.accept()

    def chosen(self) -> int:
        return self._chosen

    # 无边框窗口：按住标题行可以拖动
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_from = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_from is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_from)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_from = None
        super().mouseReleaseEvent(event)

    def center_on_parent(self) -> None:
        center_dialog(self)


def notice(parent, title: str, text: str, ok_text: str = "知道了",
           kind: str = "info", meta: str = "") -> None:
    dialog = CardDialog(parent, title=title, text=text, meta=meta, kind=kind)
    dialog.add_button(ok_text, "ok", default=True)
    dialog.center_on_parent()
    dialog.exec()

def confirm(parent, title: str, text: str, ok_text: str = "确定",
            cancel_text: str = "取消", danger: bool = False,
            meta: str = "") -> bool:
    dialog = CardDialog(parent, title=title, text=text, meta=meta,
                        kind="warn" if danger else "info")
    ok = dialog.add_button(ok_text, "danger" if danger else "ok")
    dialog.add_button(cancel_text, "ghost")
    dialog.center_on_parent()
    dialog.exec()
    return dialog.chosen() == ok


PROGRESS_QSS = QSS + """
QProgressBar {
    border:1px solid #2E3C4E; border-radius:5px; background:#1B232E;
    height:9px; text-align:center; color:transparent;
}
QProgressBar::chunk { background:#38D39F; border-radius:4px; }
"""


class ProgressCard(QDialog):
    """更新进度卡片：下载/校验/替换都用它。

    下载阶段允许取消（保留已下载部分，下次接着下）；进入替换阶段就锁住，
    避免中途取消把程序换个半截。
    """

    def __init__(self, parent=None, *, title: str = "正在更新",
                 text: str = "准备中…") -> None:
        super().__init__(parent if isinstance(parent, QWidget) else None)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        if _parent_is_topmost(parent):
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setStyleSheet(PROGRESS_QSS)
        self.setMinimumWidth(420)
        self.setMaximumWidth(560)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 20)
        root.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        color, glyph = _KIND_STYLE["info"]
        badge = QLabel(glyph)
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(26, 26)
        badge.setStyleSheet(
            f"color:#FFFFFF; background:{color}; border-radius:13px;"
            "font:700 14px 'Microsoft YaHei UI';"
        )
        head.addWidget(badge)
        self._title = QLabel(title)
        self._title.setObjectName("dlgTitle")
        head.addWidget(self._title)
        head.addStretch(1)
        root.addLayout(head)

        self._body = QLabel(text)
        self._body.setObjectName("dlgBody")
        self._body.setWordWrap(True)
        root.addWidget(self._body)

        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        root.addWidget(self._bar)

        self._buttons = QHBoxLayout()
        self._buttons.setSpacing(10)
        self._buttons.addStretch(1)
        root.addLayout(self._buttons)
        self.btn_cancel: QPushButton | None = None

    def allow_cancel(self, text: str = "取消更新") -> QPushButton:
        """只在下载阶段给取消按钮；替换阶段要把它去掉。"""
        self.hide_cancel()
        self.btn_cancel = QPushButton(text)
        self.btn_cancel.setObjectName("ghost")
        self._buttons.addWidget(self.btn_cancel)
        self.btn_cancel.show()
        return self.btn_cancel

    def hide_cancel(self) -> None:
        if self.btn_cancel is not None:
            self.btn_cancel.hide()
            self.btn_cancel.deleteLater()
            self.btn_cancel = None

    def set_status(self, text: str, percent: int | None = None) -> None:
        self._body.setText(text)
        if percent is not None:
            self._bar.setValue(max(0, min(100, int(percent))))

    def center_on_parent(self) -> None:
        center_dialog(self)

    def finish(self) -> None:
        self.accept()


def prompt(parent, title: str, text: str, *, password: bool = False,
           value: str = "", ok_text: str = "确定",
           cancel_text: str = "取消", meta: str = "") -> str | None:
    """单行输入弹窗：返回输入内容，取消返回 None。"""
    dialog = CardDialog(parent, title=title, text=text, meta=meta)
    field = dialog.add_input(password=password, value=value)
    ok = dialog.add_button(ok_text, "ok", default=True)
    dialog.add_button(cancel_text, "ghost")
    field.returnPressed.connect(lambda: dialog._pick(ok))
    dialog.center_on_parent()
    field.setFocus()
    dialog.exec()
    if dialog.chosen() != ok:
        return None
    return field.text()
