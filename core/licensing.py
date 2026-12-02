"""离线激活：Ed25519 公钥验签，私钥只由软件所有者的发码脚本持有。"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import uuid
from datetime import date
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from core import paths

PRODUCT_ID = "ppt-clock"
PUBLIC_KEY = bytes.fromhex("a4c442975a71accf7e97eddf659d84cd75c0c431871afb86d53d0246be3c291f")
CODE_PREFIX = "PPT1"


def machine_id() -> str:
    """Windows 主机安装标识 + 硬件/主机兜底，哈希后只暴露短设备码。"""
    identity = ""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Cryptography") as key:
                identity = str(winreg.QueryValueEx(key, "MachineGuid")[0])
        except (OSError, ValueError):
            pass
    if not identity:
        identity = f"{platform.node().lower()}:{uuid.getnode():012x}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20].upper()


def license_store_dir() -> Path:
    """授权文件固定放在用户目录，不跟着 exe 所在文件夹走。

    以前存在 exe 同目录，结果换个文件夹、解压一份新的、或把程序挪到别处，
    客户就会被要求重新激活——升级一次激活一次，很容易流失。
    现在统一放 %LOCALAPPDATA%/PPTTimer，程序放哪都不影响。
    """
    override_dir = os.environ.get("PPT_CLOCK_LICENSE_DIR")
    if override_dir:
        return Path(override_dir)
    candidates: list[Path] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "PPTTimer")
    candidates.append(Path.home() / ".ppt-timer")
    candidates.append(paths.data_dir())
    for folder in candidates:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".write-check"
            probe.touch()
            probe.unlink()
            return folder
        except OSError:
            continue
    return paths.data_dir()


def license_path() -> Path:
    # 测试可将授权文件隔离到临时目录，验签仍使用同一个公钥。
    override = os.environ.get("PPT_CLOCK_LICENSE_FILE")
    if override:
        return Path(override)
    return license_store_dir() / "license.json"


def _migrate_legacy_license() -> None:
    """把旧版放在 exe 目录的授权搬到新位置，老客户升级后不需要重新激活。"""
    if os.environ.get("PPT_CLOCK_LICENSE_FILE"):
        return
    target = license_path()
    if target.exists():
        return
    legacy = paths.data_dir() / "license.json"
    if not legacy.is_file() or legacy.resolve() == target.resolve():
        return
    try:
        target.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
    except OSError:
        pass


def _decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def validate(code: str, device: str | None = None, today: date | None = None) -> tuple[bool, str, dict]:
    """先验签、再核对机器和期限；绝不信任未签名的 JSON 字段。"""
    try:
        compact = re.sub(r"\s+", "", code).strip()
        prefix, body, signature = compact.split(".")
        if prefix != CODE_PREFIX or len(compact) > 4096:
            return False, "授权码格式不正确", {}
        raw, sig = _decode(body), _decode(signature)
        Ed25519PublicKey.from_public_bytes(PUBLIC_KEY).verify(sig, raw)
        info = json.loads(raw)
        if not isinstance(info, dict) or info.get("v") != 1:
            return False, "授权码版本不受支持", {}
        product = info.get("p")
        if product is not None and product != PRODUCT_ID:
            return False, "这个授权码不是给本工具的", {}
        if info.get("device") != (device or machine_id()):
            return False, "授权码与本机设备码不匹配", {}
        expiry = info.get("expires")
        if expiry is not None:
            if not isinstance(expiry, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", expiry):
                return False, "授权码期限格式错误", {}
            if (today or date.today()) > date.fromisoformat(expiry):
                return False, "授权码已过期", {}
        return True, "已激活" if expiry is None else f"有效期至 {expiry}", info
    except (ValueError, KeyError, TypeError, UnicodeError, InvalidSignature, json.JSONDecodeError):
        return False, "授权码无效或已被修改", {}


def is_trial(info: dict) -> bool:
    """试用码在载荷里带 t=1；正式码没有这个字段。"""
    return info.get("t") == 1


def trial_active() -> bool:
    ok, _message, info = installed_status()
    return bool(ok and is_trial(info))


def remaining_days(expires: str | None, today: date | None = None) -> int | None:
    """到期日当天可使用；剩余天数包含今天，永久授权返回 None。"""
    if expires is None:
        return None
    return max(0, (date.fromisoformat(expires) - (today or date.today())).days + 1)


def installed_status() -> tuple[bool, str, dict]:
    _migrate_legacy_license()
    try:
        data = json.loads(license_path().read_text(encoding="utf-8"))
        return validate(data["code"])
    except (OSError, ValueError, KeyError, TypeError):
        return False, "尚未激活", {}


def installed_code() -> str:
    _migrate_legacy_license()
    """读取本机已激活的授权码原文，用于向网站上报使用情况。"""
    try:
        data = json.loads(license_path().read_text(encoding="utf-8"))
        code = data.get("code")
        return code.strip() if isinstance(code, str) else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def activate(code: str) -> tuple[bool, str]:
    ok, message, _ = validate(code)
    if not ok:
        return False, message
    path = license_path()
    try:
        # 临时文件 + 原子替换，避免写入一半断电造成授权丢失。
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps({"code": re.sub(r"\s+", "", code)}), encoding="utf-8")
        os.replace(temp, path)
    except OSError as exc:
        return False, f"授权码有效，但保存失败：{exc}"
    return True, message
