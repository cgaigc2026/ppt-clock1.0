"""软件所有者发码工具（不要发给用户，不要打进 exe）。

用法：python issue_license.py 设备码 [--expires YYYY-MM-DD] [--key 私钥路径]
不加 --expires 表示永久授权。私钥路径默认为本脚本旁的 owner_private.pem。
"""
from __future__ import annotations

import argparse
import base64
import json
import re
from datetime import date
from pathlib import Path
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from core.licensing import PRODUCT_ID, PUBLIC_KEY


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def issue_code(device: str, expires: str | None, key_path: Path) -> str:
    """供命令行和所有者图形窗口共用的签发入口。"""
    device = device.upper().strip()
    if not re.fullmatch(r"[0-9A-F]{20}", device):
        raise ValueError("设备码必须为 20 位十六进制字符")
    if expires is not None:
        try:
            expiry = date.fromisoformat(expires)
        except ValueError as exc:
            raise ValueError("到期日格式应为 YYYY-MM-DD") from exc
        if expires != expiry.isoformat():
            raise ValueError("到期日格式应为 YYYY-MM-DD")
        if expiry < date.today():
            raise ValueError("到期日不能早于今天")
    private = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    if not isinstance(private, Ed25519PrivateKey):
        raise ValueError("私钥类型不正确")
    public = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
    if public != PUBLIC_KEY:
        raise ValueError("此私钥与当前计时后台版本不匹配，不能签发可用授权码")
    raw = json.dumps({"v": 1, "device": device, "expires": expires, "p": PRODUCT_ID},
                     separators=(",", ":"), sort_keys=True).encode("utf-8")
    return "PPT1." + b64(raw) + "." + b64(private.sign(raw))


def main() -> None:
    parser = argparse.ArgumentParser(description="给 PPT 计时器后台签发离线授权码")
    parser.add_argument("device", help="激活窗口中显示的 20 位设备码")
    parser.add_argument("--expires", help="到期日期 YYYY-MM-DD（当日仍可使用；省略表示永久）")
    root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    parser.add_argument("--key", type=Path, default=root / "owner_private.pem")
    args = parser.parse_args()
    try:
        print(issue_code(args.device, args.expires, args.key))
    except (ValueError, OSError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
