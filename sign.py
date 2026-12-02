"""exe 代码签名（可选）。

未签名的 exe 在客户电脑上会触发 SmartScreen「Windows 已保护你的电脑」，
很多人到这里就放弃了。买了证书后，把证书指纹填到环境变量即可自动签名：

    set PPT_CLOCK_CERT_SHA1=<证书指纹>
    python build.py

证书说明（2023 年 6 月之后的新规）：
  * 代码签名证书必须存放在硬件令牌（USB Key）或云 HSM 里，不能再导入普通 PFX；
  * signtool 用 /sha1 <指纹> 从证书库选证书，令牌插在电脑上即可；
  * EV 证书能立刻建立 SmartScreen 信誉，OV 证书需要累积下载量后才不报；
  * 时间戳必须带，否则证书过期后已签名的旧 exe 会失效。

没配证书时本模块全部跳过，构建流程不受影响。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

CERT_SHA1 = os.environ.get("PPT_CLOCK_CERT_SHA1", "").strip()
TIMESTAMP_URL = os.environ.get("PPT_CLOCK_TIMESTAMP_URL", "http://timestamp.digicert.com")


def find_signtool() -> Path | None:
    """在 Windows SDK 安装目录里找 signtool.exe，取版本号最大的一份。"""
    if sys.platform != "win32":
        return None
    roots = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
    ]
    candidates: list[Path] = []
    for root in roots:
        base = root / "Windows Kits" / "10" / "bin"
        if not base.is_dir():
            continue
        for version in base.iterdir():
            for arch in ("x64", "x86"):
                candidate = version / arch / "signtool.exe"
                if candidate.is_file():
                    candidates.append(candidate)
    if not candidates:
        return None
    return sorted(candidates)[-1]


def available() -> bool:
    return bool(CERT_SHA1) and find_signtool() is not None


def sign(path: str | Path) -> bool:
    """对单个文件签名并加时间戳；未配置证书时返回 True（视为跳过）。"""
    if not CERT_SHA1:
        return True
    tool = find_signtool()
    if tool is None:
        print("[warn] 找不到 signtool.exe，请安装 Windows SDK 后重试")
        return False
    command = [
        str(tool), "sign",
        "/sha1", CERT_SHA1,
        "/fd", "sha256",
        "/tr", TIMESTAMP_URL,
        "/td", "sha256",
        str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"[fail] 签名失败 {Path(path).name}: {result.stderr.strip() or result.stdout.strip()}")
        return False
    print(f"[sign] {Path(path).name} 已签名")
    return True


def describe() -> str:
    if not CERT_SHA1:
        return "未配置签名证书（未签名，客户首次运行会被 SmartScreen 拦截）"
    tool = find_signtool()
    if tool is None:
        return "已配置证书指纹，但本机找不到 signtool.exe"
    return f"将使用证书 {CERT_SHA1[:12]}… 签名，signtool: {tool}"
