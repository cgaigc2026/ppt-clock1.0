"""首次运行激活窗口；后台服务启动前必须先完成激活。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from core import licensing


class ActivationDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("PPT 计时器 · 授权激活")
        self.setMinimumWidth(530)
        self.setStyleSheet("""
            QDialog { background:#10151c; color:#e6ebf2; }
            QLabel { color:#e6ebf2; font: 13px 'Microsoft YaHei UI'; }
            QLabel#title { font-size:19px; font-weight:700; }
            QLabel#hint { color:#9aa8b9; }
            QLabel#error { color:#ff8e91; }
            QLineEdit { background:#1b2530; color:white; border:1px solid #405064;
                        border-radius:6px; padding:9px; }
            QPushButton { background:#273440; color:#e6ebf2; border:0; border-radius:6px; padding:9px 16px; }
            QPushButton#activate { background:#38d39f; color:#09271e; font-weight:700; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(12)
        title = QLabel("输入授权码，激活计时后台")
        title.setObjectName("title")
        layout.addWidget(title)
        hint = QLabel("后台电脑激活一次即可；演讲端连接后台使用，无需单独输入授权码。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        row = QHBoxLayout()
        self.device = QLabel("设备码：" + licensing.machine_id())
        self.device.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.device, 1)
        copy = QPushButton("复制设备码")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(licensing.machine_id()))
        row.addWidget(copy)
        layout.addLayout(row)
        layout.addWidget(QLabel("将上面的设备码发给发码方，收到授权码后粘贴到下面："))
        self.input = QLineEdit()
        self.input.setPlaceholderText("PPT1.……")
        self.input.returnPressed.connect(self._activate)
        layout.addWidget(self.input)
        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("退出")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        submit = QPushButton("激活并进入")
        submit.setObjectName("activate")
        submit.clicked.connect(self._activate)
        actions.addWidget(submit)
        layout.addLayout(actions)

    def _activate(self) -> None:
        ok, text = licensing.activate(self.input.text())
        if ok:
            self.accept()
        else:
            self.error.setText(text)
