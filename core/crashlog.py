"""崩溃与异常日志。

客户现场出问题时，光说“打不开”没法排查。这里把三层信息都落到本地文件：

1. Python 未捕获异常（含子线程），记录完整堆栈；
2. Qt 的 critical / fatal 消息，保留最近若干条作为上下文；
3. 原生崩溃（访问越界、DLL 问题）用 faulthandler 单独记一份。

日志放在数据目录的 logs/ 下，只保留最近 20 个文件，不会无限增长。
不上传、不含讲者内容，只记录版本号、系统信息和堆栈。
"""

from __future__ import annotations

import faulthandler
import platform
import sys
import threading
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path

KEEP_FILES = 20
_QT_RING: deque[str] = deque(maxlen=40)
_FAULT_FILE = None
_CURRENT: Path | None = None
_APP_NAME = "未知"


def log_dir() -> Path:
    from core import paths

    folder = paths.data_dir() / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _prune(folder: Path) -> None:
    files = sorted(folder.glob("*.log"), key=lambda item: item.stat().st_mtime, reverse=True)
    for stale in files[KEEP_FILES:]:
        try:
            stale.unlink()
        except OSError:
            pass


def write(kind: str, detail: str) -> Path:
    """写一份日志，返回路径。同一次运行里会追加到同一个文件。"""
    global _CURRENT
    folder = log_dir()
    stamp = datetime.now()
    path = _CURRENT if _CURRENT is not None and _CURRENT.exists() else None
    if path is None:
        path = folder / f"{stamp:%Y%m%d-%H%M%S}-{kind}.log"
        _CURRENT = path
        from core import paths

        header = [
            f"时间：{stamp:%Y-%m-%d %H:%M:%S}",
            f"类型：{kind}",
            f"程序：{_APP_NAME} v{paths.APP_VERSION}",
            f"系统：{platform.platform()}  Python {sys.version.split()[0]}",
            f"数据目录：{paths.data_dir()}",
            "",
        ]
        try:
            path.write_text("\n".join(header), encoding="utf-8")
        except OSError:
            return path
    block = [f"\n===== {stamp:%Y-%m-%d %H:%M:%S} {kind} =====", detail.rstrip(), ""]
    if _QT_RING:
        block.append("--- 最近的 Qt 消息 ---")
        block.extend(_QT_RING)
        block.append("")
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(block))
    except OSError:
        pass
    _prune(folder)
    return path


def _exception_hook(exc_type, exc, tb) -> None:
    detail = "".join(traceback.format_exception(exc_type, exc, tb))
    write("exception", detail)
    sys.__excepthook__(exc_type, exc, tb)


def _thread_hook(args) -> None:
    detail = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
    write("thread", f"线程：{args.thread.name if args.thread else '未知'}\n{detail}")


def install(app_name: str) -> None:
    """在创建 QApplication 之前调用。"""
    global _APP_NAME, _CURRENT
    _APP_NAME = app_name
    _CURRENT = None
    sys.excepthook = _exception_hook
    threading.excepthook = _thread_hook

    # 原生崩溃：直接写文件，进程挂了也能留下现场
    global _FAULT_FILE
    try:
        _FAULT_FILE = open(log_dir() / "faulthandler.log", "a", encoding="utf-8")
        faulthandler.enable(file=_FAULT_FILE)
    except (OSError, ValueError):
        pass


def install_qt() -> None:
    """创建 QApplication 之后调用：收集 Qt 自己的告警。"""
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    levels = {
        QtMsgType.QtWarningMsg: "WARN",
        QtMsgType.QtCriticalMsg: "CRIT",
        QtMsgType.QtFatalMsg: "FATAL",
        QtMsgType.QtInfoMsg: "INFO",
        QtMsgType.QtDebugMsg: "DEBUG",
    }

    def handler(mode, context, message) -> None:
        level = levels.get(mode, "MSG")
        if level in ("CRIT", "FATAL"):
            _QT_RING.append(f"[{level}] {message}")
            if level == "FATAL":
                write("qt-fatal", message)
        return

    qInstallMessageHandler(handler)


def recent(limit: int = 5) -> list[Path]:
    folder = log_dir()
    files = sorted(folder.glob("*.log"), key=lambda item: item.stat().st_mtime, reverse=True)
    return files[:limit]
