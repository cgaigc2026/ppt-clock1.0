"""用假对象验证 PPT COM 解析逻辑。

本机没装 PowerPoint，但可以照着对象模型伪造一份：
    Application.SlideShowWindows.Count
    Application.SlideShowWindows(1).View.State
    Application.SlideShowWindows(1).View.Slide.SlideIndex
    Application.SlideShowWindows(1).View.Slide.Parent.Slides.Count

跑：python tests/ppt_mock.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import core.ppt_watcher as pw

fails: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    print(f"  {'ok  ' if cond else 'FAIL'} {name} {extra if not cond else ''}")
    if not cond:
        fails.append(name)


class Slides:
    def __init__(self, n: int) -> None:
        self.Count = n


class Presentation:
    def __init__(self, n: int) -> None:
        self.Slides = Slides(n)


class Slide:
    def __init__(self, idx: int, total: int) -> None:
        self.SlideIndex = idx
        self.Parent = Presentation(total)


class View:
    def __init__(self, state: int, idx: int, total: int) -> None:
        self.State = state
        self.Slide = Slide(idx, total)
        self.calls: list[str] = []

    def Next(self) -> None:
        self.calls.append("next")
        self.Slide.SlideIndex = min(self.Slide.SlideIndex + 1, self.Slide.Parent.Slides.Count)

    def Previous(self) -> None:
        self.calls.append("prev")
        self.Slide.SlideIndex = max(self.Slide.SlideIndex - 1, 1)

    def Exit(self) -> None:
        self.calls.append("exit")


class SlideShowWindow:
    def __init__(self, view: View) -> None:
        self.View = view


class SlideShowWindows:
    def __init__(self, win: SlideShowWindow | None) -> None:
        self._win = win

    @property
    def Count(self) -> int:
        return 1 if self._win else 0

    def __call__(self, idx: int) -> SlideShowWindow:
        if not self._win:
            raise RuntimeError("no show window")
        return self._win


class FakeApp:
    Name = "Microsoft PowerPoint"

    def __init__(self, win: SlideShowWindow | None) -> None:
        self.SlideShowWindows = SlideShowWindows(win)


def install(app) -> pw.PptWatcher:
    """把假 app 塞进 watcher，不启后台线程，直接调 _poll。"""
    w = pw.PptWatcher()
    w._app = app

    def fake_connect():
        return app

    w._connect = fake_connect          # type: ignore[method-assign]
    return w


print("[1] 正常放映，第 5/28 页")
view = View(pw.SS_RUNNING, 5, 28)
w = install(FakeApp(SlideShowWindow(view)))
w._poll()
check("判定放映中", w.presenting is True)
check("读到页码 5", w.page == 5, str(w.page))
check("读到总页 28", w.total == 28, str(w.total))
check("来源标 PowerPoint", w.source == "PowerPoint", w.source)

print("[2] 翻页（PPT 自己翻）")
view.Slide.SlideIndex = 6
w._poll()
check("页码跟着变", w.page == 6, str(w.page))

print("[3] 黑屏 B 键 —— 仍在放映，计时不能停")
view.State = pw.SS_BLACK
w._poll()
check("黑屏算放映中", w.presenting is True)

print("[4] 暂停态")
view.State = pw.SS_PAUSED
w._poll()
check("暂停算放映中", w.presenting is True)

print("[5] 退出放映")
empty = FakeApp(None)
w2 = install(empty)
w2._poll()
check("未放映", w2.presenting is False)
check("页码归零", w2.page == 0)

print("[6] 遥控翻页指令")
view.State = pw.SS_RUNNING
w._cmds.put("next")
w._drain_commands()
check("调用了 View.Next", "next" in view.calls, str(view.calls))
w._cmds.put("prev")
w._drain_commands()
check("调用了 View.Previous", "prev" in view.calls, str(view.calls))

print("[6b] COM 读取异常立即回退，不保留放映旧状态")
class BrokenView:
    @property
    def State(self):
        raise RuntimeError("COM view unavailable")

broken = install(FakeApp(SlideShowWindow(BrokenView())))
broken._set(True, 3, 18, "PowerPoint")
broken._fallback = lambda: broken._set(False, 0, 18, "")  # 模拟窗口已退出
broken._poll()
check("退出放映后 COM 异常不再保持放映", not broken.presenting and broken.page == 0)

print("[6c] COM 不在放映时尝试窗口翻页")
window_cmds = []
window_watcher = install(FakeApp(None))
window_watcher._window_page = lambda cmd: window_cmds.append(cmd) or True
window_watcher.next_slide()
window_watcher.prev_slide()
window_watcher._drain_commands()
check("窗口 PPT/PDF 能接到前后翻页", window_cmds == ["next", "prev"], str(window_cmds))

print("[7] COM 拿不到时退化不崩")
w3 = pw.PptWatcher()
w3._connect = lambda: None        # type: ignore[method-assign]
w3._fallback = lambda: w3._set(False, 0, 0, "")   # type: ignore[method-assign]
w3._poll()
check("优雅退化", w3.presenting is False)

print("[7b] 已打开 PPT 未放映时可识别 PDF 全屏")
pdf_active = install(FakeApp(None))
pdf_active._fallback = lambda: pdf_active._set(True, 0, 0, "PDF") or True
pdf_active._poll()
check("PPT COM 空闲时 PDF 可触发放映", pdf_active.presenting and pdf_active.source == "PDF")
pdf_active._fallback = lambda: False
pdf_active._poll()
check("PDF 退出全屏后可恢复未放映", not pdf_active.presenting)

print("[8] 事件落到计时引擎")
from core.timer_engine import TimerEngine, Speaker   # noqa: E402

e = TimerEngine()
e.speakers = [Speaker(name="张主任", minutes=20)]
view.State = pw.SS_RUNNING
w._poll()
e.on_ppt_state(w.presenting, w.page, w.total, w.source)
check("引擎记录页码", e.snapshot()["page"] == 6, str(e.snapshot()["page"]))
check("引擎记录总页", e.snapshot()["page_total"] == 28)
check("放映开始自动起表", e.maybe_autostart() is True and e.running)


class IdleApp:
    """PPT 开着但没放映 —— 只有 ActivePresentation 可读。"""

    Name = "Microsoft PowerPoint"

    def __init__(self, n: int, name: str = "疑难病例讨论.pptx") -> None:
        self.SlideShowWindows = SlideShowWindows(None)
        self.ActivePresentation = type(
            "P", (), {"Slides": Slides(n), "Name": name}
        )()


print("[9] 没放映也读得到总页数（开讲前就能显示）")
w4 = install(IdleApp(15))
w4._poll()
check("判定未放映", w4.presenting is False)
check("读到总页 15", w4.total == 15, str(w4.total))
check("读到文件名", w4.filename == "疑难病例讨论.pptx", w4.filename)

print("[10] 放映视图里 Slide.Parent 直接是 Slides 集合的版本")
class SlideDirect:
    def __init__(self, idx: int, slides) -> None:
        self.SlideIndex = idx
        self.Parent = slides


class ViewDirect:
    def __init__(self) -> None:
        self.State = pw.SS_RUNNING
        self.Slide = SlideDirect(3, Slides(20))


w5 = install(FakeApp(SlideShowWindow(ViewDirect())))
w5._poll()
check("退路读到总页 20", w5.total == 20, str(w5.total))
check("章节页读到 3", w5.page == 3, str(w5.page))

print("[11] 稿件关闭 → 总页归零")
w6 = install(IdleApp(0))
w4._poll()
check("开着稿件有页数", w4.total == 15, str(w4.total))
w6._poll()
check("关掉后归零", w6.total == 0, str(w6.total))

print("[12] 引擎在放映结束后清掉总页")
e2 = TimerEngine()
e2.on_ppt_state(True, 4, 30, "PPT")
check("放映中有总页", e2.snapshot()["page_total"] == 30, str(e2.snapshot()["page_total"]))
e2.on_ppt_state(False, 0, 0, "")
check("结束后清掉", e2.snapshot()["page_total"] == 0, str(e2.snapshot()["page_total"]))
e2.on_ppt_state(False, 0, 12, "")
check("稿件仍开着则保留页数", e2.snapshot()["page_total"] == 12,
      str(e2.snapshot()["page_total"]))
e2.on_ppt_state(True, 2, 0, "PPT", "另一份稿子.pptx")
check("换稿后清掉旧页数", e2.snapshot()["page_total"] == 0,
      str(e2.snapshot()["page_total"]))

print()
if fails:
    print(f"失败 {len(fails)} 项: {', '.join(fails)}")
    sys.exit(1)
print("PPT 跟随逻辑全部通过")
