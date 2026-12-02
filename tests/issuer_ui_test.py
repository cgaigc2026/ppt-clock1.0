"""所有者发码界面离屏测试，不生成客户授权文件。"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QApplication
from core import licensing
from issuer_app import IssuerWindow


def check(name: str, value: bool) -> None:
    assert value, name
    print("  ok  " + name)


def run() -> None:
    app = QApplication(["issuer-ui-test", "-platform", "offscreen"])
    win = IssuerWindow(ROOT / "owner_private.pem")
    win.show()
    app.processEvents()
    check("默认一年且到期日期只读", win.duration.currentData() == 12 and not win.expiry.isEnabled())
    for months in (1, 3, 6, 12, 24, 36):
        win.duration.setCurrentIndex(win.duration.findData(months))
        check(f"预设 {months} 个月到期日正确", win.expiry.date() ==
              QDate.currentDate().addMonths(months).addDays(-1))
    check("私钥路径状态显示已找到", "已找到" in win.key_label.text())
    win.device_input.setText("wrong")
    win._generate()
    check("错误设备码不能签发", not win.code_output.toPlainText() and "失败" in win.status.text())
    device = licensing.machine_id()
    win.device_input.setText(device.lower())
    win.duration.setCurrentIndex(win.duration.findData("permanent"))
    win._generate()
    code = win.code_output.toPlainText()
    check("永久码通过客户端验签", licensing.validate(code)[0])
    win._copy()
    check("复制按钮拿到完整授权码", app.clipboard().text() == code)
    win.duration.setCurrentIndex(win.duration.findData("custom"))
    check("切换自定义会清旧码并启用日期", not win.code_output.toPlainText() and win.expiry.isEnabled())
    tomorrow = date.today() + timedelta(days=1)
    win.expiry.setDate(QDate(tomorrow.year, tomorrow.month, tomorrow.day))
    win._generate()
    code = win.code_output.toPlainText()
    check("限期码通过客户端验签", licensing.validate(code)[0])
    check("限期码过期后失效", not licensing.validate(code, today=tomorrow + timedelta(days=1))[0])
    win.device_input.setText("A" * 20)
    check("更改设备码会清掉已签发结果", not win.code_output.toPlainText())
    win.close()
    print("发码界面测试全部通过")


if __name__ == "__main__":
    run()
