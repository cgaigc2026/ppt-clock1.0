"""离线授权单元测试，不读写真实 license.json。"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import licensing


def check(name: str, value: bool) -> None:
    assert value, name
    print("  ok  " + name)


def issue(device: str, expiry: str | None = None) -> str:
    args = [sys.executable, str(ROOT / "issue_license.py"), device]
    if expiry:
        args += ["--expires", expiry]
    return subprocess.check_output(args, text=True).strip()


def run() -> None:
    device = licensing.machine_id()
    check("设备码稳定且仅包含 20 位十六进制字符", len(device) == 20 and all(c in "0123456789ABCDEF" for c in device))
    code = issue(device)
    check("签发的永久码验签通过", licensing.validate(code)[0])
    from issue_license import issue_code
    wrong_pem = Path(tempfile.gettempdir()) / "ppt_clock_test_wrong_key.pem"
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    wrong_pem.write_bytes(Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ))
    try:
        try:
            issue_code(device, None, wrong_pem)
            wrong_rejected = False
        except ValueError:
            wrong_rejected = True
        check("发码时拒绝与当前客户端不匹配的私钥", wrong_rejected)
    finally:
        wrong_pem.unlink(missing_ok=True)
    check("设备不匹配被拒绝", not licensing.validate(code, device="A" * 20)[0])
    check("截断授权码被拒绝", not licensing.validate(code[:-12])[0])
    parts = code.split(".")
    data = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    data["device"] = "A" * 20
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    check("修改授权内容无法伪造签名", not licensing.validate("PPT1." + forged + "." + parts[2])[0])
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    timed = issue(device, tomorrow)
    check("未来有效期正常", licensing.validate(timed)[0])
    check("过期被拒绝", not licensing.validate(timed, today=date.today() + timedelta(days=2))[0])
    check("错误设备码不能签发", subprocess.run([sys.executable, str(ROOT / "issue_license.py"), "bad"], capture_output=True).returncode != 0)

    old = os.environ.get("PPT_CLOCK_LICENSE_FILE")
    with tempfile.TemporaryDirectory() as temp:
        os.environ["PPT_CLOCK_LICENSE_FILE"] = str(Path(temp) / "license.json")
        try:
            check("初始未激活", not licensing.installed_status()[0])
            check("错误码无法激活", not licensing.activate("INVALID")[0])
            from PySide6.QtWidgets import QApplication, QDialog
            from ui.activation_dialog import ActivationDialog
            app = QApplication.instance() or QApplication(["-platform", "offscreen"])
            dialog = ActivationDialog()
            check("激活窗口展示本机设备码", device in dialog.device.text())
            dialog.input.setText("INVALID")
            dialog._activate()
            check("错误码停留激活窗口并提示", bool(dialog.error.text()) and dialog.result() != QDialog.Accepted)
            dialog.input.setText(code)
            dialog._activate()
            check("正确码激活窗口关闭并持久化", dialog.result() == QDialog.Accepted and licensing.installed_status()[0])
            dialog.deleteLater()
            Path(os.environ["PPT_CLOCK_LICENSE_FILE"]).write_text('{"code":"tampered"}', encoding="utf-8")
            check("篡改本地授权文件会被发现", not licensing.installed_status()[0])
        finally:
            if old is None:
                os.environ.pop("PPT_CLOCK_LICENSE_FILE", None)
            else:
                os.environ["PPT_CLOCK_LICENSE_FILE"] = old
    print("授权测试全部通过")


if __name__ == "__main__":
    run()
