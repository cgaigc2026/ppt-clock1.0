"""置顶窗口上的右键菜单。

坑在哪：无边框计时窗带 WindowStaysOnTopHint，在 Windows 上就带 WS_EX_TOPMOST；
而 QMenu 弹出时只是个普通 popup，没有 TOPMOST 标记。
系统的分层规则是「topmost 永远盖住非 topmost」，所以菜单虽然是自己弹的，
却会被自己的窗口压在下面 —— 看起来就是"菜单跑到窗口背后去了"。

两条一起做才稳：
1. 给 QMenu 本身加 WindowStaysOnTopHint（弹之前加，不能弹完再加，否则会闪一下）；
2. 弹出后用 SetWindowPos 再钉一次 —— 有的机器上 Qt 只在窗口创建时应用这个标记，
   而 popup 是复用的，光设 flag 不一定重新生效。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QMenu

try:
    import win32con
    import win32gui
    HAS_WIN32 = True
except Exception:                      # pragma: no cover - 非 Windows
    HAS_WIN32 = False


def force_topmost(widget) -> None:
    """把任意窗口钉到 topmost 层（失败就算了，不影响功能）。"""
    if not HAS_WIN32:
        return
    try:
        win32gui.SetWindowPos(
            int(widget.winId()), win32con.HWND_TOPMOST, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )
    except Exception:
        pass


def mark_topmost(menu: QMenu) -> None:
    """给菜单打上 topmost 标记 —— 必须在弹出之前调，弹完再设会闪一下。"""
    menu.setWindowFlag(Qt.WindowStaysOnTopHint, True)


def popup_menu(menu: QMenu, global_pos):
    """在置顶窗口里弹菜单，返回选中项供模态操作在菜单关闭后处理。"""
    mark_topmost(menu)
    # popup 窗口要等 exec 里才真正建出来，所以延后一帧再钉
    QTimer.singleShot(30, lambda: force_topmost(menu))
    return menu.exec(global_pos)
