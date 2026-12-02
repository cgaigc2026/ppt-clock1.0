"""程序内自更新：校验升级包 → 替换程序文件 → 延时重启。

Windows 不允许直接覆盖正在运行的 exe，但允许改名。所以先在同目录把
旧文件改名成 .old，再把新文件放到原名，最后让程序退出、由带
``--relaunch-delay`` 的自身进程重新拉起。整个过程不需要用户手动下载
任何文件，也不依赖 .bat/.ps1 脚本（中文路径不会被编码搞坏）。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

APP_FILES = ("计时后台.exe", "演讲端.exe")
OLD_SUFFIX = ".old"
NEW_SUFFIX = ".new"
RELAUNCH_FLAG = "--relaunch-delay"
RELAUNCH_ENV = "PPT_CLOCK_RELAUNCH"


class UpdateError(Exception):
    """升级过程中的可预期失败，直接展示给用户。"""


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def app_dir() -> Path:
    """程序所在目录：打包后是 exe 旁边，源码运行时是项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def temp_package_path() -> Path:
    folder = Path(tempfile.gettempdir()) / "ppt-clock-update"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"update-{int(time.time())}.zip"


def record_path():
    from core import paths

    return paths.data_dir() / "update.json"


def installed_sha() -> str:
    """上次成功安装的升级包摘要；用于识别“同版本重发”。"""
    try:
        import json

        data = json.loads(record_path().read_text(encoding="utf-8"))
        value = data.get("sha256")
        return value.lower() if isinstance(value, str) else ""
    except (OSError, ValueError, TypeError):
        return ""


def remember_sha(digest: str) -> None:
    if not digest:
        return
    try:
        import json

        record_path().write_text(json.dumps({"sha256": digest.lower()}), encoding="utf-8")
    except OSError:
        pass


def verify_package(zip_path: str | Path, expected_sha256: str) -> None:
    """整包摘要必须与网站公布的一致，否则拒绝安装。"""
    actual = sha256_file(zip_path)
    expected = (expected_sha256 or "").strip().lower()
    if not expected or actual != expected:
        raise UpdateError(
            "升级包校验失败，文件可能下载不完整。\n"
            f"期望 {expected or '（空）'}\n实际 {actual}"
        )


def _staged_entries(zip_path: Path) -> dict[str, zipfile.ZipInfo]:
    """包里必须只有根目录的两个 exe，防止被塞进别的文件。"""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
            entries = {info.filename: info for info in archive.infolist()}
    except zipfile.BadZipFile as exc:
        raise UpdateError("升级包不是有效的 ZIP 文件。") from exc
    unknown = [name for name in names if name not in APP_FILES]
    if unknown:
        raise UpdateError("升级包内含未知文件：" + "、".join(unknown[:5]))
    if not entries:
        raise UpdateError("升级包是空的。")
    return entries


def apply_package(zip_path: str | Path, target_dir: str | Path | None = None) -> list[str]:
    """把包里与本地同名的程序替换成新版，返回被替换的文件名。"""
    zip_path = Path(zip_path)
    target = Path(target_dir) if target_dir is not None else app_dir()
    entries = _staged_entries(zip_path)

    staged: list[tuple[str, Path]] = []
    with zipfile.ZipFile(zip_path) as archive:
        for name in entries:
            destination = target / (name + NEW_SUFFIX)
            if not (target / name).exists():
                continue  # 这台机器没有这个程序，跳过
            with archive.open(name) as source, open(destination, "wb") as sink:
                while True:
                    chunk = source.read(1 << 20)
                    if not chunk:
                        break
                    sink.write(chunk)
            with open(destination, "rb") as check:
                if check.read(2) != b"MZ":
                    destination.unlink(missing_ok=True)
                    raise UpdateError(f"升级包里的 {name} 不是可执行文件。")
            staged.append((name, destination))

    if not staged:
        raise UpdateError("升级包里没有本机已有的程序，已取消更新。")

    replaced: list[tuple[str, Path]] = []
    try:
        for name, destination in staged:
            live = target / name
            backup = target / (name + OLD_SUFFIX)
            if backup.exists():
                try:
                    backup.unlink()
                except OSError:
                    raise UpdateError(
                        f"旧文件 {backup.name} 被占用，请先关闭其它程序后重试。"
                    )
            live.rename(backup)          # 运行中的 exe 也允许改名
            destination.rename(live)
            replaced.append((name, backup))
    except OSError as exc:
        for name, backup in replaced:    # 回滚已替换的部分
            live = target / name
            try:
                live.unlink(missing_ok=True)
                backup.rename(live)
            except OSError:
                pass
        for _, destination in staged:
            destination.unlink(missing_ok=True)
        raise UpdateError(f"写入程序目录失败：{exc}") from exc

    return [name for name, _ in replaced]


def cleanup_old(target_dir: str | Path | None = None) -> None:
    """删掉上次更新留下的 .old；正在运行的旧进程退出后就能删掉。"""
    target = Path(target_dir) if target_dir is not None else app_dir()
    for name in APP_FILES:
        leftover = target / (name + OLD_SUFFIX)
        if leftover.exists():
            try:
                leftover.unlink()
            except OSError:
                pass
        stale = target / (name + NEW_SUFFIX)
        if stale.exists():
            try:
                stale.unlink()
            except OSError:
                pass


def _child_env() -> dict[str, str]:
    """去掉 PyInstaller 的临时解包目录变量，否则子进程会指向已删除的目录。"""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("_PYI") and not key.startswith("_MEI")
    }
    env[RELAUNCH_ENV] = "1"
    return env


def _self_command() -> list[str]:
    """重新拉起自己：打包后是 exe，源码运行是 python + 脚本。"""
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable))]
    return [sys.executable, str(Path(sys.argv[0]).resolve())]


def relaunch_command(delay: int = 4) -> list[str]:
    return _self_command() + [RELAUNCH_FLAG, str(delay)]


def _log(message: str) -> None:
    """把更新动作写进日志，出问题时能查到底是哪一步没走通。"""
    try:
        from core import crashlog

        crashlog.write("update", message)
    except Exception:  # noqa: BLE001
        pass


def restart_later(delay: int = 4) -> bool:
    """拉起一个只负责等待的自身进程，等旧进程退出后再打开新程序。"""
    command = relaunch_command(delay)
    try:
        process = subprocess.Popen(
            command,
            close_fds=True,
            env=_child_env(),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        _log(f"已安排重启：{delay} 秒后拉起，等待进程 pid={process.pid}")
        return True
    except OSError as exc:
        _log(f"安排重启失败：{exc}")
        return False


def handle_relaunch_request(argv: list[str]) -> bool:
    """带 --relaunch-delay 启动时：等旧进程退出，再打开正式程序。"""
    if RELAUNCH_FLAG not in argv:
        return False
    delay = 4.0
    try:
        delay = float(argv[argv.index(RELAUNCH_FLAG) + 1])
    except (ValueError, IndexError):
        pass
    waited = max(1.0, min(30.0, delay))
    _log(f"重启等待开始：{waited} 秒（参数 {argv}）")
    time.sleep(waited)
    try:
        process = subprocess.Popen(
            _self_command(),
            close_fds=True,
            env=_child_env(),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        _log(f"重启已拉起 pid={process.pid}，等待进程退出")
    except OSError as exc:
        _log(f"重启拉起失败：{exc}，5 秒后重试一次")
        time.sleep(5)
        try:
            retry = subprocess.Popen(_self_command(), close_fds=True, env=_child_env())
            _log(f"重启重试成功 pid={retry.pid}")
        except OSError as again:
            _log(f"重启重试仍失败：{again}")
    return True
