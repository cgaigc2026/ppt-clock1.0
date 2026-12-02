"""PPT 计时器所有者专用的离线发码窗口；不启动 HTTP 服务。"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateEdit, QFileDialog, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from issue_license import issue_code

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
DEFAULT_KEY = ROOT / "owner_private.pem"
if not DEFAULT_KEY.exists() and (ROOT.parent / "owner_private.pem").is_file():
    DEFAULT_KEY = ROOT.parent / "owner_private.pem"


class IssuerWindow(QWidget):
    def __init__(self, key_path: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("PPT 计时器 · 授权码发放（所有者专用）")
        self.setMinimumSize(700, 570)
        self.key_path = key_path or DEFAULT_KEY
        self.setStyleSheet("""
            QWidget { background:#111821; color:#e6edf4; font:13px 'Microsoft YaHei UI'; }
            QFrame#card { background:#1a2531; border:1px solid #344556; border-radius:10px; }
            QLabel#title { font-size:21px; font-weight:700; }
            QLabel#hint { color:#9babbc; }
            QLabel#key { color:#f0bc70; }
            QLabel#status { color:#5de0b1; }
            QLineEdit, QTextEdit, QDateEdit, QComboBox { background:#0f1720; color:#e9f6ff;
                border:1px solid #415568; border-radius:6px; padding:9px; }
            QPushButton { background:#293949; color:#e9f6ff; border:0; border-radius:7px; padding:10px 15px; }
            QPushButton:hover { background:#344d60; }
            QPushButton#primary { background:#42d9a7; color:#073126; font-weight:700; }
            QPushButton#primary:hover { background:#70e8bc; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 24)
        outer.setSpacing(12)
        title = QLabel("发放授权码")
        title.setObjectName("title")
        outer.addWidget(title)
        hint = QLabel("仅在你自己的电脑使用。客户发来后台激活窗口上的设备码后，在这里生成授权码。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(QLabel("客户设备码（20 位）："))
        self.device_input = QLineEdit()
        self.device_input.setPlaceholderText("粘贴客户激活窗口显示的设备码")
        self.device_input.setMaxLength(40)
        self.device_input.textChanged.connect(self._clear_result)
        layout.addWidget(self.device_input)

        layout.addWidget(QLabel("授权时长："))
        dates = QHBoxLayout()
        self.duration = QComboBox()
        for label, months in (("1 个月", 1), ("3 个月", 3), ("6 个月", 6),
                              ("1 年", 12), ("2 年", 24), ("3 年", 36)):
            self.duration.addItem(label, months)
        self.duration.addItem("自定义时长", "custom")
        self.duration.addItem("永久授权", "permanent")
        self.duration.setCurrentIndex(3)  # 默认 1 年；永久授权必须主动选择
        self.duration.setMinimumWidth(160)
        self.duration.currentIndexChanged.connect(self._on_duration_changed)
        dates.addWidget(self.duration)
        dates.addSpacing(14)
        dates.addWidget(QLabel("到期日期（含当天）："))
        self.expiry = QDateEdit()
        self.expiry.setCalendarPopup(True)
        self.expiry.setDisplayFormat("yyyy-MM-dd")
        self.expiry.setMinimumDate(QDate.currentDate())
        self.expiry.setDate(QDate.currentDate().addYears(1).addDays(-1))
        self.expiry.setEnabled(False)
        self.expiry.dateChanged.connect(self._on_expiry_changed)
        dates.addWidget(self.expiry)
        dates.addStretch()
        layout.addLayout(dates)
        self.expiry_hint = QLabel()
        self.expiry_hint.setObjectName("hint")
        self.expiry_hint.setWordWrap(True)
        layout.addWidget(self.expiry_hint)

        key_row = QHBoxLayout()
        self.key_label = QLabel()
        self.key_label.setObjectName("key")
        self.key_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        key_row.addWidget(self.key_label, 1)
        browse = QPushButton("选择私钥…")
        browse.clicked.connect(self._browse_key)
        key_row.addWidget(browse)
        layout.addLayout(key_row)
        self._show_key_status()

        make = QPushButton("生成授权码")
        make.setObjectName("primary")
        make.clicked.connect(self._generate)
        layout.addWidget(make)
        layout.addWidget(QLabel("生成结果（复制整段发送给客户）："))
        self.code_output = QTextEdit()
        self.code_output.setReadOnly(True)
        self.code_output.setPlaceholderText("生成后会显示在这里")
        self.code_output.setMinimumHeight(84)
        layout.addWidget(self.code_output)
        copy = QPushButton("复制授权码")
        copy.clicked.connect(self._copy)
        layout.addWidget(copy)
        outer.addWidget(card)
        self.status = QLabel("私钥务必妥善保管，不要把本工具或私钥发给客户。")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self._on_duration_changed()

    def _show_key_status(self) -> None:
        self.key_label.setText("私钥：" + str(self.key_path) + ("（已找到）" if self.key_path.is_file() else "（未找到）"))

    def _clear_result(self, *_args) -> None:
        self.code_output.clear()
        self.status.setText("输入参数已变化，请重新生成授权码。")

    def _on_duration_changed(self, *_args) -> None:
        choice = self.duration.currentData()
        today = QDate.currentDate()
        self.expiry.setMinimumDate(today)
        if isinstance(choice, int):
            # 月/年按自然月计算：从签发当日起，至 N 个月后的前一天（含）有效。
            self.expiry.blockSignals(True)
            self.expiry.setDate(today.addMonths(choice).addDays(-1))
            self.expiry.blockSignals(False)
        self.expiry.setEnabled(choice == "custom")
        if choice == "permanent":
            self.expiry_hint.setText("永久授权不会自动到期，请确认后再发放。")
        elif choice == "custom":
            self.expiry_hint.setText("自定义：选择截止日期；到期日当天仍可使用。")
        else:
            self.expiry_hint.setText(
                f"从今天 {today.toString('yyyy-MM-dd')} 起，按自然月计算；"
                f"截至 {self.expiry.date().toString('yyyy-MM-dd')}（含当天）。"
            )
        self._clear_result()

    def _on_expiry_changed(self, *_args) -> None:
        if self.duration.currentData() == "custom":
            self.expiry_hint.setText(
                f"自定义授权：截至 {self.expiry.date().toString('yyyy-MM-dd')}（含当天）。"
            )
        self._clear_result()

    def _browse_key(self) -> None:
        file, _ = QFileDialog.getOpenFileName(self, "选择所有者私钥", str(self.key_path.parent), "PEM 私钥 (*.pem)")
        if file:
            self.key_path = Path(file)
            self._show_key_status()
            self._clear_result()

    def _generate(self) -> None:
        expiry = (None if self.duration.currentData() == "permanent"
                  else self.expiry.date().toString("yyyy-MM-dd"))
        try:
            code = issue_code(self.device_input.text(), expiry, self.key_path)
        except (ValueError, OSError, TypeError) as exc:
            self.code_output.clear()
            self.status.setText("生成失败：" + str(exc))
            return
        self.code_output.setPlainText(code)
        self.status.setText("签发成功：永久有效。" if expiry is None else
                            f"签发成功：{self.duration.currentText()}，截至 {expiry}（含当天）。")

    def _copy(self) -> None:
        code = self.code_output.toPlainText().strip()
        if not code:
            self.status.setText("请先生成授权码。")
            return
        QApplication.clipboard().setText(code)
        self.status.setText("已复制授权码，可粘贴发送给客户；不要发送私钥。")


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("PPT 计时器授权码发放")
    win = IssuerWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
