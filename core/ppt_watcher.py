"""PPT 放映跟随器。

策略：轮询 COM，而不是挂事件回调。
  挂事件（WithEvents）需要消息泵 + 跨线程调度，PPT 一崩溃整个计时器就僵死；
  轮询每 400ms 读一次视图状态，稳、可自愈、还不受线程模型限制。

兼容：
  * Microsoft PowerPoint  -> ProgID "PowerPoint.Application"
  * WPS 演示             -> ProgID "KWPP.Application"
  两者 SlideShowWindows / View 对象模型基本一致。

兜底：
  COM 拿不到或 PPT 未放映时退化为全屏窗口探测；识别常见 PDF 阅读器，
  只能知道"在放映"和"不在了"，拿不到 PDF 页码。未知阅读器需现场验证。
"""

from __future__ import annotations

import queue
import threading
import time

try:
    import pythoncom
    import win32com.client
    import win32gui
    import win32process
    HAS_WIN32 = True
except Exception:              # pragma: no cover - 非 Windows 环境
    HAS_WIN32 = False


PROGIDS = [
    ("PowerPoint", "PowerPoint.Application"),
    ("WPS", "KWPP.Application"),
]

# ppSlideShowState
SS_RUNNING = 1
SS_PAUSED = 2
SS_BLACK = 3
SS_WHITE = 4
SS_DONE = 5

# 放映窗口类名（不同 Office 版本/窗口模式）
SHOW_CLASSES = {"screenClass", "PP12FrameClass", "PPTFrameClass"}
PDF_VIEWERS = {"AcroRd32.exe", "Acrobat.exe", "FoxitPDFReader.exe", "FoxitReader.exe",
               "SumatraPDF.exe", "PDFXEdit.exe", "msedge.exe", "chrome.exe", "firefox.exe", "wpspdf.exe"}
PDF_TITLES = (".pdf", " - pdf", "pdf 阅读器", "pdf reader", "pdf viewer", "pdf - ")
PDF_VIEWERS = {name.lower() for name in PDF_VIEWERS}


def _pdf_viewer_window(hwnd: int) -> bool:
    """只认常见 PDF 阅读器的全屏文件窗口；普通浏览器视频不应触发计时。"""
    try:
        import os
        import ctypes
        from ctypes import wintypes
        _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
        query = ctypes.windll.kernel32
        query.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        query.OpenProcess.restype = wintypes.HANDLE
        query.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                     wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        query.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = query.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            buf = ctypes.create_unicode_buffer(1024)
            length = wintypes.DWORD(len(buf))
            if not query.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(length)):
                return False
            name = os.path.basename(buf.value).lower()
        finally:
            query.CloseHandle(handle)
        title = win32gui.GetWindowText(hwnd).lower()
        return (name in PDF_VIEWERS
                and (name not in {"msedge.exe", "chrome.exe", "firefox.exe"}
                     or any(mark in title for mark in PDF_TITLES)))
    except Exception:
        return False


class PptWatcher:
    """后台线程：既上报放映状态，也接受翻页指令。"""

    def __init__(self, interval: float = 0.4) -> None:
        self.interval = interval
        self.presenting = False
        self.page = 0
        self.total = 0
        self.source = ""
        self.filename = ""          # 当前放映的 PPT 文件名，用于匹配时长表
        self.view_state = 0
        self.last_error = ""

        self._cmds: queue.Queue[str] = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._app = None
        self._app_err_at = 0.0

    # ------------------------------------------------------------ 生命周期

    def start(self) -> None:
        if not HAS_WIN32 or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="ppt-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.5)

    def _run(self) -> None:
        pythoncom.CoInitialize()
        try:
            while not self._stop.is_set():
                self._drain_commands()
                try:
                    self._poll()
                except Exception as exc:      # noqa: BLE001
                    self.last_error = str(exc)
                    self._fallback()  # 意外失败也不允许陈旧“正在放映”永久留存
                self._stop.wait(self.interval)
        finally:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass

    # ------------------------------------------------------------ 指令

    def next_slide(self) -> None:
        self._cmds.put("next")

    def prev_slide(self) -> None:
        self._cmds.put("prev")

    def goto_end(self) -> None:
        self._cmds.put("end")

    def blackout(self) -> None:
        """计时结束时把放映切黑屏，按任意键可退出（和 PPT 按 B 一致）。"""
        self._cmds.put("black")

    def _drain_commands(self) -> None:
        while True:
            try:
                cmd = self._cmds.get_nowait()
            except queue.Empty:
                return
            try:
                app = self._connect()
                # PDF 覆盖在 PPT 上方时，优先翻当前投影窗口而非后台的 PPT。
                _hwnd, source = self._show_window()
                if cmd in ("next", "prev") and source == "PDF":
                    if not self._window_page(cmd):
                        self.last_error = "PDF 窗口翻页失败"
                    continue
                if app and app.SlideShowWindows.Count:
                    view = app.SlideShowWindows(1).View
                    if cmd == "next":
                        view.Next()
                    elif cmd == "prev":
                        view.Previous()
                    elif cmd == "end":
                        view.Exit()
                    elif cmd == "black":
                        view.State = SS_BLACK
                elif cmd in ("next", "prev") and not self._window_page(cmd):
                    self.last_error = "没有找到可翻页的全屏 PPT/PDF 窗口"
            except Exception as exc:          # noqa: BLE001
                self.last_error = f"翻页失败: {exc}"

    def _window_page(self, cmd: str) -> bool:
        """COM 之外的 PDF/PPT：仅向已识别的全屏放映窗口发送方向键。"""
        import win32api
        import win32con
        hwnd, _source = self._show_window()
        if not hwnd:
            return False
        try:
            if win32gui.GetAncestor(win32gui.GetForegroundWindow(), win32con.GA_ROOT) != hwnd:
                win32gui.SetForegroundWindow(hwnd)
            if win32gui.GetAncestor(win32gui.GetForegroundWindow(), win32con.GA_ROOT) != hwnd:
                self.last_error = "无法激活放映窗口，未发送翻页按键"
                return False
            key = win32con.VK_RIGHT if cmd == "next" else win32con.VK_LEFT
            win32api.keybd_event(key, 0, 0, 0)
            win32api.keybd_event(key, 0, win32con.KEYEVENTF_KEYUP, 0)
            return True
        except Exception as exc:
            self.last_error = f"窗口翻页失败: {exc}"
            return False

    # ------------------------------------------------------------ COM

    def _connect(self):
        """连上正在运行的 PPT/WPS。找不到就返回 None，并做 3 秒冷却避免反复抛错。"""
        if self._app is not None:
            try:
                _ = self._app.SlideShowWindows.Count
                return self._app
            except Exception:
                self._app = None

        now = time.time()
        if now - self._app_err_at < 3.0:
            return None

        for _label, progid in PROGIDS:
            try:
                self._app = win32com.client.GetActiveObject(progid)
                return self._app
            except Exception:
                continue

        self._app_err_at = now
        return None

    def _poll(self) -> None:
        app = self._connect()
        if app is None:
            self._fallback()
            return

        try:
            count = app.SlideShowWindows.Count
        except Exception:
            self._app = None
            self._fallback()
            return

        if not count:
            # PDF 全屏可能与已打开但未放映的 PPT 同时存在；先看真实窗口。
            if self._fallback():
                return
            # 没在放映也读一次「当前打开的稿子共几页」，
            # 这样开讲前主持台和演讲端就能显示总页数，不用等放映。
            total = self._slide_total(app)
            fname = self._pres_name(app)
            if total:
                self.total = total
            if fname:
                self.filename = fname
            self._set(False, 0, total, "")
            return

        try:
            win = app.SlideShowWindows(1)
            view = win.View
            state = int(view.State)
            page = int(view.Slide.SlideIndex)
        except Exception as exc:              # noqa: BLE001
            self.last_error = str(exc)
            self._fallback()  # COM 间歇性失效时不能一直保留“放映中”的旧状态
            return

        total = self._slide_total(app, view) or self.total
        fname = self._pres_name(app, view) or self.filename

        name = str(getattr(app, "Name", ""))
        label = "PowerPoint" if "PowerPoint" in name else ("WPS" if "WPS" in name else "PPT")

        # 黑屏/白屏也是"正在放映"，只是没画面，计时不该停
        presenting = state in (SS_RUNNING, SS_PAUSED, SS_BLACK, SS_WHITE)
        self.view_state = state
        self.filename = fname
        self._set(presenting, page, total, label)

    # ------------------------------------------------------------ 对象模型

    def _slide_total(self, app, view=None) -> int:
        """总页数。PowerPoint 和 WPS 在这里给的对象不一定一样，按三条路试。

        view.Slide.Parent 的版本差异：
          * 多数版本 → Presentation，下面有 .Slides
          * 少数版本 → 直接给 Slides 集合，只有 .Count
        放映视图拿不到就退回 ActivePresentation，再不行返回 0（调用方会沿用旧值）。
        """
        if view is not None:
            try:
                node = view.Slide.Parent
                slides = getattr(node, "Slides", None)
                if slides is not None:
                    n = int(slides.Count)
                    if n:
                        return n
                else:
                    n = int(node.Count)       # Parent 本身就是 Slides 集合
                    if n:
                        return n
            except Exception:
                pass
        try:
            return int(app.ActivePresentation.Slides.Count)
        except Exception:
            return 0

    def _pres_name(self, app, view=None) -> str:
        """当前演示文稿的文件名（带扩展名），用来匹配时长表。"""
        if view is not None:
            try:
                name = str(getattr(view.Slide.Parent, "Name", "") or "")
                if name:
                    return name
            except Exception:
                pass
        try:
            return str(getattr(app.ActivePresentation, "Name", "") or "")
        except Exception:
            return ""

    def _show_window(self) -> tuple[int, str]:
        """返回最上层已识别的全屏放映窗口，避免翻动被覆盖的旧窗口。"""
        try:
            import win32api
            import win32con
            matches: list[tuple[int, str]] = []
            def cb(hwnd, _):
                if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                    return
                try:
                    cls = win32gui.GetClassName(hwnd)
                    title = win32gui.GetWindowText(hwnd)
                    rect = win32gui.GetWindowRect(hwnd)
                    width, height = rect[2] - rect[0], rect[3] - rect[1]
                    monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
                    bounds = win32api.GetMonitorInfo(monitor)["Monitor"]
                    if not (width >= 400 and height >= 300
                            and rect[0] <= bounds[0] + 12 and rect[1] <= bounds[1] + 12
                            and rect[2] >= bounds[2] - 12 and rect[3] >= bounds[3] - 12):
                        return
                    if cls in SHOW_CLASSES or "幻灯片放映" in title or "slide show" in title.lower():
                        matches.append((hwnd, "窗口探测"))
                    elif _pdf_viewer_window(hwnd):
                        placement = win32gui.GetWindowPlacement(hwnd)
                        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
                        if placement[1] != win32con.SW_SHOWMAXIMIZED or not style & win32con.WS_CAPTION:
                            matches.append((hwnd, "PDF"))
                except Exception:
                    return
            win32gui.EnumWindows(cb, None)
            return matches[0] if matches else (0, "")
        except Exception:
            return 0, ""

    def _fallback(self) -> bool:
        """COM 不可用或未放映时探测可识别的全屏 PPT/PDF。"""
        hwnd, source = self._show_window()
        found = bool(hwnd)
        self._set(found, self.page if found else 0, 0 if source == "PDF" else self.total,
                  source)
        if source == "PDF" or (not found and self.filename.lower().endswith(".pdf")):
            self.filename = ""
        return found

    def _set(self, presenting: bool, page: int, total: int, source: str) -> None:
        self.presenting = presenting
        self.total = int(total or 0)
        self.page = page
        self.source = source

    def snapshot(self) -> dict:
        return {
            "presenting": self.presenting,
            "page": self.page,
            "total": self.total,
            "source": self.source,
            "state": self.view_state,
            "error": self.last_error,
        }
