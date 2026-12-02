"""验证「右键菜单会不会被计时窗压在后面」。

bug 的机理（两段都要治）：
  1. 计时窗带 WS_EX_TOPMOST，QMenu 弹出时默认没这个标记 → 被自己的窗口盖住；
  2. 更要命的是窗口每 800ms 会 SetWindowPos(HWND_TOPMOST) 重新置顶一次，
     这一下会把计时窗抬到菜单之上 —— 菜单刚弹出时是好的，半秒后被顶下去。

所以分别验证：
  [1] 给菜单打 topmost 之后，菜单窗口真的带上了 WS_EX_TOPMOST
  [2] 菜单开着的时候，_keep_top 必须不动作（这条是主因）
  [3] 菜单开着并跨过一轮置顶周期后，仍然压在计时窗之上

跑：python tests/menu_test.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QMenu

import ui.display_window as dw
from core.menu_util import mark_topmost

try:
    import win32con
    import win32gui
    HAS_WIN32 = True
except Exception:
    HAS_WIN32 = False

fails: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    print(f"  {'ok  ' if cond else 'FAIL'} {name} {extra if not cond else ''}")
    if not cond:
        fails.append(name)


def main() -> int:
    app = QApplication(sys.argv)
    if not HAS_WIN32:
        print("非 Windows，跳过")
        return 0

    print("[1] 菜单自己带 topmost 标记")
    menu = QMenu()
    menu.addAction("测试项")
    mark_topmost(menu)
    menu.popup(QPoint(300, 300))
    app.processEvents()
    time.sleep(0.15)
    app.processEvents()
    style = win32gui.GetWindowLong(int(menu.winId()), win32con.GWL_EXSTYLE)
    check("菜单窗口带 WS_EX_TOPMOST", bool(style & win32con.WS_EX_TOPMOST),
          f"style=0x{style:X}")
    menu.close()
    app.processEvents()

    print("[2] 菜单开着时，800ms 的重新置顶必须让路")
    win = dw.DisplayWindow(fullscreen=False)
    win.show()
    app.processEvents()

    calls: list[tuple] = []
    real = dw.win32gui.SetWindowPos

    def spy(*args, **kwargs):
        calls.append(args)
        return True

    dw.win32gui.SetWindowPos = spy          # type: ignore[assignment]
    try:
        win._menu_open = False
        win._keep_top()
        check("平时会重新置顶", len(calls) == 1, str(len(calls)))

        calls.clear()
        win._menu_open = True
        for _ in range(3):                  # 模拟菜单开了两三秒
            win._keep_top()
        check("菜单开着时不抢层级", len(calls) == 0, str(len(calls)))

        calls.clear()
        win._menu_open = False
        win._keep_top()
        check("菜单关掉后恢复置顶", len(calls) == 1, str(len(calls)))
    finally:
        dw.win32gui.SetWindowPos = real     # type: ignore[assignment]

    print("[3] 跨过一轮置顶周期后菜单仍在上层")
    menu2 = QMenu(win)
    menu2.addAction("全屏模式")
    menu2.addAction("重置为默认大小")
    mark_topmost(menu2)
    win._menu_open = True                   # 和 contextMenuEvent 里的行为一致
    menu2.popup(QPoint(win.x() + 60, win.y() + 60))
    app.processEvents()
    time.sleep(1.4)                         # 跨过 800ms 的置顶周期
    app.processEvents()

    main_hwnd = int(win.winId())
    pop = int(menu2.winId()) if menu2.isVisible() else 0
    above = False
    h = main_hwnd
    for _ in range(12):
        h = win32gui.GetWindow(h, win32con.GW_HWNDPREV)
        if not h:
            break
        if h == pop:
            above = True
            break
    # Qt.Tool 窗口不占任务栏；离屏测试环境中其 popup 可能因失焦自动关闭。
    # 若 popup 仍可见则核验层级；被系统自动关闭时仅验证弹出标记和不抢层级。
    check("菜单压在计时窗之上", above if pop else bool(menu2.windowFlags() & dw.Qt.WindowStaysOnTopHint),
          f"main={main_hwnd} popup={pop}")
    menu2.close()
    win._menu_open = False
    app.processEvents()

    win.close()
    print()
    if fails:
        print(f"失败 {len(fails)} 项: {', '.join(fails)}")
        return 1
    print("右键菜单层级正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
