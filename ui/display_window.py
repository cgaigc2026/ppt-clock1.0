"""演讲端显示窗 —— 只负责把服务器给的数字画出来。

自己不判断业务，颜色/字体/透明度全从 /api/display 拿，
所以后台改一次设置，所有屏幕立刻一致。

两种模式：
  * 窗口模式：小卡片，浮在 PPT 上（同机放 PPT 用）—— 可拖动、可拖右下角自由缩放
  * 全屏模式：铺满屏幕，巨字（纯投屏机用）

窗口模式的字号不写死，全部按窗口尺寸成比例算，
所以拖多大字就多大，不会出现大窗口里挤着几个小字。
"""

from __future__ import annotations

from PySide6.QtCore import (
    Qt, QPoint, QRect, QRectF, QSize, QTimer, Signal, QPropertyAnimation,
    QAbstractNativeEventFilter,
)
from PySide6.QtGui import (
    QColor, QGuiApplication, QPainter, QPainterPath, QFont, QFontMetrics,
    QAction, QPen,
)
from PySide6.QtWidgets import (
    QWidget, QLabel, QVBoxLayout, QHBoxLayout, QMenu, QGraphicsOpacityEffect,
    QPushButton, QSpinBox,
)

from core.timer_engine import fmt, countdown_text
from core.menu_util import popup_menu

try:
    import win32con
    import win32gui
    HAS_WIN32 = True
except Exception:
    HAS_WIN32 = False


# 默认是紧凑计时牌；字号优先占满窗口，减少无用留白。
BASE_W, BASE_H = 170.0, 82.0
GRIP = 22                 # 右下角缩放热区边长
MIN_W, MIN_H = 170, 82


def rect_on_any_screen(rect: QRect, threshold: float = 0.5) -> bool:
    """窗口是否有足够面积落在某块屏幕上。"""
    if rect.width() <= 0 or rect.height() <= 0:
        return False
    area = rect.width() * rect.height()
    for screen in QGuiApplication.screens():
        overlap = screen.availableGeometry().intersected(rect)
        if overlap.isValid() and overlap.width() * overlap.height() >= area * threshold:
            return True
    return False


def centered_on_primary(rect: QRect) -> QRect:
    """把窗口挪到主屏中央，保留原尺寸。"""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return rect
    available = screen.availableGeometry()
    moved = QRect(rect)
    moved.moveCenter(available.center())
    return moved


class RightClickFilter(QAbstractNativeEventFilter):
    """直接听 Windows 的右键消息。

    计时牌是无边框 + 不激活 + 置顶的工具窗，实测 Qt 层面收不到鼠标事件
    （WindowFromPoint 明明指着它），右键菜单自然弹不出来。这里绕开 Qt 的
    控件分发，直接从原生消息里截 WM_RBUTTONUP / WM_CONTEXTMENU。
    """

    def __init__(self, hwnd: int, callback) -> None:
        super().__init__()
        self._hwnd = int(hwnd)
        self._callback = callback

    def nativeEventFilter(self, event_type, message):   # noqa: N802
        if event_type not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        try:
            import ctypes
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
            if msg.hwnd != self._hwnd:
                return False, 0
            if msg.message in (0x0205, 0x007B):      # WM_RBUTTONUP / WM_CONTEXTMENU
                global_x = ctypes.c_short(msg.lParam & 0xFFFF).value
                global_y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                QTimer.singleShot(0, lambda: self._callback(global_x, global_y))
                return True, 0
        except Exception:                             # noqa: BLE001
            return False, 0
        return False, 0


class DisplayWindow(QWidget):
    sizeChanged = Signal()      # 用户手动改了大小/位置，外层负责存盘
    minimizeRequested = Signal()  # 隐藏计时牌但保持演讲端运行
    exitRequested = Signal()
    standaloneToggle = Signal()   # 单机版：开始 / 暂停
    standaloneReset = Signal()    # 单机版：重置
    standaloneMinutes = Signal(int)  # 单机版：本场时长
    standaloneAskMinutes = Signal()  # 单机版：弹窗问时长
    standaloneStyle = Signal()       # 单机版：显示设置（颜色/透明度）

    def __init__(self, fullscreen: bool = False, screen_index: int = 0) -> None:
        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setWindowTitle("演讲端计时")

        self.fullscreen = fullscreen
        # 全屏要铺在哪块屏：双屏现场（笔记本 + 投影）必须能指定，
        # 否则 showFullScreen 会按系统默认跑到主屏，投影上什么也没有。
        self.screen_index = max(0, int(screen_index or 0))
        self.fg = "#F2F5F9"
        self.bg = "#0E1117"
        self.opacity = 0.88
        self.scale = 1.0
        self.remote_scale = 1.0      # 服务器端给的 scale，只用来定初始大小
        self.font_family = "Bahnschrift"
        self.show_page = True
        self.show_next = True
        self.show_name = True

        self._manual = False         # 用户手动调过尺寸后，服务端 scale 不再覆盖
        self._hooked_screen = False
        self._tiny = False           # 窗口小到只够放数字
        self._menu_open = False      # 菜单弹出期间不要重新置顶，否则会把菜单压下去
        self._drag: QPoint | None = None
        self._rs: tuple[QPoint, QSize] | None = None
        self._last_key = ""
        self._geo_before_full: QRect | None = None
        self._standalone = False

        self.lbl_name = QLabel(self)
        self.lbl_name.setAlignment(Qt.AlignCenter)
        self.lbl_time = QLabel(self)
        self.lbl_time.setAlignment(Qt.AlignCenter)
        # 用透明度缓慢起伏，不改变字体宽度或窗口大小；仅最后 10 秒且运行时启用。
        self._time_effect = QGraphicsOpacityEffect(self.lbl_time)
        self._time_effect.setOpacity(1.0)
        self.lbl_time.setGraphicsEffect(self._time_effect)
        self._breath = QPropertyAnimation(self._time_effect, b"opacity", self)
        self._breath.setDuration(1050)
        self._breath.setStartValue(1.0)
        self._breath.setKeyValueAt(0.5, 0.48)
        self._breath.setEndValue(1.0)
        self._breath.setLoopCount(-1)
        self._breath.finished.connect(self._restore_time_opacity)
        self._breathing = False
        self._overtime = False
        self._running = False
        self._quota = 0.0
        self.lbl_sub = QLabel(self)
        self.lbl_sub.setAlignment(Qt.AlignCenter)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 5, 14, 5)
        lay.setSpacing(0)
        lay.addWidget(self.lbl_name)
        lay.addWidget(self.lbl_time, 1)
        lay.addWidget(self.lbl_sub)

        from ui.quick_menu import QuickMenu

        self.quick = QuickMenu(None)
        self.quick.picked.connect(self._quick_action)

        self.setMinimumSize(MIN_W, MIN_H)
        self._apply_mode(initial=True)

        # PPT 全屏放映窗口本身是 topmost，谁最后 raise 谁在上面，
        # 所以定期重新固定一次，不然会被放映盖住。
        self._top_timer = QTimer(self)
        self._top_timer.timeout.connect(self._keep_top)
        self._top_timer.start(800)

    # ------------------------------------------------------------ 尺寸/外观

    @staticmethod
    def screens() -> list:
        """当前所有显示器。全屏铺哪块由 screen_index 决定。"""
        try:
            return list(QGuiApplication.screens())
        except Exception:
            return []

    def screen_label(self, index: int | None = None) -> str:
        screens = self.screens()
        i = self.screen_index if index is None else index
        if not 0 <= i < len(screens):
            return f"屏幕 {i + 1}"
        g = screens[i].geometry()
        return f"屏幕 {i + 1}  {g.width()}×{g.height()}"

    def _apply_target_screen(self) -> None:
        """把窗口搬到目标屏再全屏。

        只做 setGeometry 不够 —— Qt 的 showFullScreen 会按窗口"所属屏"走，
        所以还要把 windowHandle 的 screen 显式换掉，双屏才不会铺错。
        """
        screens = self.screens()
        if not screens:
            return
        self.screen_index = max(0, min(self.screen_index, len(screens) - 1))
        scr = screens[self.screen_index]
        self.setWindowState(Qt.WindowNoState)
        self.setGeometry(scr.geometry())
        handle = self.windowHandle()
        if handle is not None:
            try:
                handle.setScreen(scr)
            except Exception:
                pass

    def set_screen(self, index: int, recenter: bool = True) -> None:
        """指定全屏铺在哪块屏（右键菜单 / 命令行用）。

        recenter=False 时只记录屏幕归属、不移动窗口 —— 远程精确设坐标时
        必须这样，否则会被这里的"居中到该屏"覆盖掉。
        """
        screens = self.screens()
        if not screens:
            return
        self.screen_index = max(0, min(int(index), len(screens) - 1))
        if self.fullscreen:
            self._apply_mode()
            self.show()
        else:
            if recenter:
                # 窗口模式：把卡片挪到那块屏中间，方便先拖好再全屏
                scr = screens[self.screen_index]
                g = scr.availableGeometry()
                self.move(g.x() + max(0, (g.width() - self.width()) // 2),
                          g.y() + max(0, (g.height() - self.height()) // 2))
            self._relayout()
        self.sizeChanged.emit()

    def _sync_screen_index(self) -> None:
        """窗口模式被拖到另一块屏后，记住那块，下次全屏就铺那儿。"""
        if self.fullscreen:
            return
        scr = self.screen()
        screens = self.screens()
        if scr is not None and scr in screens:
            self.screen_index = screens.index(scr)

    def apply_geometry(self, geo: list[int] | None) -> None:
        """恢复上次的窗口位置和大小（[x, y, w, h]）。

        投影仪拔掉、分辨率变小、换显示器之后，上次保存的坐标可能已经不在任何
        屏幕上——那样窗口只剩任务栏图标，看着就像“没打开”。所以这里必须校验。
        """
        if not geo or len(geo) != 4 or self.fullscreen:
            return
        try:
            x, y, w, h = (int(v) for v in geo)
        except (TypeError, ValueError):
            return
        w = max(MIN_W, w)
        h = max(MIN_H, h)
        rect = QRect(x, y, w, h)
        if not rect_on_any_screen(rect):
            rect = centered_on_primary(rect)
        self._manual = True
        self.setGeometry(rect)
        self._relayout()

    def _apply_mode(self, initial: bool = False) -> None:
        if self.fullscreen:
            self._geo_before_full = self.geometry()
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)
            self._apply_target_screen()
            self.showFullScreen()
            self._relayout()
        else:
            self.setWindowState(Qt.WindowNoState)
            self.setMinimumSize(MIN_W, MIN_H)
            self.setMaximumSize(16777215, 16777215)
            if initial and not self._manual:
                self.resize(int(BASE_W * self.scale), int(BASE_H * self.scale))
            self._relayout()

    def _relayout(self) -> None:
        """紧凑布局：按剩余高度和文本实际像素宽度尽可能放大时间。"""
        if getattr(self, "_laying_out", False):
            return
        self._laying_out = True
        try:
            self._relayout_body()
        finally:
            self._laying_out = False

    def _relayout_body(self) -> None:
        w = max(1, self.width())
        h = max(1, self.height())

        if self.fullscreen:
            mx = max(18, int(w * 0.025))
            my = max(14, int(h * 0.035))
            name_pt = max(11, int(h * 0.019))
            sub_pt = max(9, int(h * 0.014))
            self._tiny = False
        else:
            mx = max(9, int(w * 0.04))
            my = max(4, int(h * 0.045))
            self._tiny = h < 112 or w < 230
            name_pt = 0 if self._tiny else max(9, int(h * 0.075))
            sub_pt = 0 if self._tiny else max(8, int(h * 0.060))

        lay = self.layout()
        lay.setContentsMargins(mx, my, mx, my)
        lay.setSpacing(max(0, int(h * 0.012)))
        self.lbl_name.setVisible(not self._tiny and bool(self.lbl_name.text()))
        self.lbl_sub.setVisible(not self._tiny and bool(self.lbl_sub.text()))
        if name_pt:
            self.lbl_name.setFont(QFont("Microsoft YaHei UI", name_pt, QFont.DemiBold))
        if sub_pt:
            self.lbl_sub.setFont(QFont("Microsoft YaHei UI", sub_pt))

        # QFontMetrics 以窗口实际显示内容测宽，兼容更长的超时前缀和更换字体。
        sample = self.lbl_time.text() or "00:00"
        if len(sample) < 5:
            sample = "00:00"
        available_w = max(1, w - 2 * mx - 8)
        side_h = (self.lbl_name.fontMetrics().height() + lay.spacing() if self.lbl_name.isVisible() else 0)
        side_h += (self.lbl_sub.fontMetrics().height() + lay.spacing() if self.lbl_sub.isVisible() else 0)
        available_h = max(16, h - 2 * my - side_h - 4)
        point = max(10, min(int(available_h / 1.5), int(available_w / 3)))
        while point > 10:
            metrics = QFontMetrics(self._digits_font(point))
            if metrics.horizontalAdvance(sample) <= available_w and metrics.height() <= available_h:
                break
            point -= 1
        self.lbl_time.setFont(self._digits_font(point))
        self.update()

    def _digits_font(self, point: int) -> QFont:
        """等宽数字字体。

        Bahnschrift 的数字是比例宽度（1 比 0 窄一截），秒数一跳，整串宽度就变，
        居中重排时数字会左右抖。打开 OpenType 的 tnum（表格数字）后，
        0-9 全部等宽，整串宽度恒定，看着才像 Flip Clock 那样稳。
        """
        font = QFont(self.font_family, point, QFont.DemiBold)
        try:
            font.setFeature(QFont.Tag("tnum"), 1)
        except (AttributeError, TypeError):
            pass
        return font

    def clamp_to_screen(self) -> None:
        """窗口不能比屏幕还大，否则会顶到边缘、鼠标抓不到右下角改大小。"""
        screen = QGuiApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        usable = screen.availableGeometry()
        width = min(self.width(), usable.width())
        height = min(self.height(), usable.height())
        if (width, height) != (self.width(), self.height()):
            self.resize(width, height)
        rect = QRect(self.pos(), self.size())
        if not rect_on_any_screen(rect, threshold=0.9):
            moved = rect
            if moved.right() > usable.right():
                moved.moveRight(usable.right())
            if moved.bottom() > usable.bottom():
                moved.moveBottom(usable.bottom())
            if moved.left() < usable.left():
                moved.moveLeft(usable.left())
            if moved.top() < usable.top():
                moved.moveTop(usable.top())
            self.move(moved.topLeft())

    def reset_size(self) -> None:
        """回到服务器端设定的字号/尺寸。"""
        self._manual = False
        self.scale = self.remote_scale
        if self.fullscreen:
            self._apply_mode()
        else:
            self.resize(int(BASE_W * self.scale), int(BASE_H * self.scale))
            self._relayout()
        self.sizeChanged.emit()

    def toggle_fullscreen(self) -> None:
        going_full = not self.fullscreen
        if going_full:
            self._sync_screen_index()      # 从卡片所在那块屏进入全屏
        self.fullscreen = going_full
        self.setWindowState(Qt.WindowNoState)
        self.showNormal()
        if not self.fullscreen and self._geo_before_full:
            self.setGeometry(self._geo_before_full)
        self._apply_mode(initial=False)
        self.show()
        self.sizeChanged.emit()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if not self.fullscreen:
            self.scale = max(0.5, min(3.2, self.height() / BASE_H))
        self._relayout()
        self.sizeChanged.emit()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        # 拖到另一块屏幕后也要存盘（多屏场景）
        if not self._hooked_screen:
            self._hooked_screen = True
            h = self.windowHandle()
            if h is not None:
                try:
                    h.screenChanged.connect(lambda _s: self.sizeChanged.emit())
                except Exception:
                    pass

    # ------------------------------------------------------------ 数据

    def apply(self, p: dict) -> None:
        self.fg = p.get("fg") or "#F2F5F9"
        self.bg = p.get("bg") or "#0E1117"
        self.opacity = float(p.get("opacity") or 0.88)
        self._running = bool(p.get("running"))
        self._quota = float(p.get("quota") or 0.0)
        self.font_family = p.get("font_family") or "Bahnschrift"
        self.show_page = bool(p.get("show_page", True))
        self.show_next = bool(p.get("show_next", True))
        self.show_name = bool(p.get("show_name", True))

        # 服务端改字号：只在用户没手调过尺寸时才跟着变，避免抢用户的操作
        want_scale = float(p.get("scale") or 1.0)
        if abs(want_scale - self.remote_scale) > 1e-6:
            self.remote_scale = want_scale
            if not self.fullscreen and not self._manual:
                self.scale = want_scale
                self.resize(int(BASE_W * self.scale), int(BASE_H * self.scale))

        # 计时引擎的快照里叫 remaining，服务端下发的叫 seconds，两种都认。
        seconds_value = p.get("seconds")
        if seconds_value is None:
            seconds_value = p.get("remaining", 0.0)
        self.set_seconds(float(seconds_value or 0.0),
                         overtime_prefix=p.get("overtime_prefix", "-"),
                         count_up=bool(p.get("count_up")))

        name = p.get("name") or ""
        title = p.get("title") or ""
        full = f"{name}" + (f"  ·  {title}" if title else "")
        if not self.show_name or self._standalone:
            full = ""          # 单机版屏幕上只留倒计时数字
        fm = QFontMetrics(self.lbl_name.font())
        avail = max(60, self.width() - int(self.width() * 0.12))
        self.lbl_name.setText(fm.elidedText(full, Qt.ElideRight, avail) if full else "")
        self.lbl_name.setVisible(bool(self.lbl_name.text()) and not self._tiny)

        page = p.get("page") or 0
        total = p.get("page_total") or 0
        bits = []
        if self.show_page and total:
            # 放映中给"第几页/共几页"；还没开始放映时只知道总页数
            bits.append(f"{page} / {total}" if page else f"共 {total} 页")
        if self.show_next and p.get("next_name"):
            bits.append(f"下一位 {p['next_name']}")
        sub_text = "　·　".join(bits)
        # 底部这行要避开右下角缩放手柄，否则字会被斜线压住
        fm2 = QFontMetrics(self.lbl_sub.font())
        avail2 = max(40, self.width() - 2 * GRIP - 8)
        if sub_text:
            sub_text = fm2.elidedText(sub_text, Qt.ElideRight, avail2)
        self.lbl_sub.setText(sub_text)
        self.lbl_sub.setVisible((bool(sub_text) or self.fullscreen) and not self._tiny)

        self._apply_colors()
        self._relayout()
        self.update()

    def _restore_time_opacity(self) -> None:
        self._time_effect.setOpacity(1.0)

    def _set_breathing(self, enabled: bool) -> None:
        if enabled == self._breathing:
            return
        self._breathing = enabled
        if enabled:
            self._breath.start()
        else:
            self._breath.stop()
            self._restore_time_opacity()

    def _apply_colors(self) -> None:
        # 超时态与普通警示态区分：高亮暖白数字 + 深红背景，始终保证对比度。
        fg = "#FFF4CE" if self._overtime else self.fg
        self.lbl_time.setStyleSheet(f"color:{fg};background:transparent;")
        self.lbl_name.setStyleSheet(f"color:{fg};background:transparent;")
        self.lbl_sub.setStyleSheet(f"color:{fg};background:transparent;")
        self.update()

    def set_standalone(self, enabled: bool) -> None:
        """单机版：只显示数字，操作放右键菜单里。"""
        self._standalone = bool(enabled)
        self._relayout()

    def set_run_label(self, running: bool) -> None:
        self._running = bool(running)

    def show_connecting(self) -> None:
        """后台未就绪时不显示过时的倒计时数字。"""
        self._set_breathing(False)
        self._overtime = False
        self._last_key = ""
        self.lbl_time.setText("正在连接....")
        self.lbl_name.setText("")
        self.lbl_sub.setText("")
        self._apply_colors()
        self._relayout()

    def set_seconds(self, seconds: float, overtime_prefix: str = "-", count_up: bool = False) -> None:
        """seconds 已经由调用方做本地插值，这里只负责排版。"""
        overtime = seconds <= -1.0 if not count_up else self._quota > 0 and seconds > self._quota
        if overtime != self._overtime:
            self._overtime = overtime
            self._apply_colors()
        # 边界含 10.0 秒，不含 0：暂停或超时后立即恢复常亮。
        self._set_breathing(self._running and not count_up and 0 < seconds <= 10.0)
        text = fmt(seconds) if count_up else countdown_text(seconds, overtime_prefix)
        if text != self._last_key:
            self._last_key = text
            self.lbl_time.setText(text)
            if not getattr(self, "_laying_out", False):
                self._relayout()

    # ------------------------------------------------------------ 绘制

    def _background_color(self) -> QColor:
        c = QColor("#B41420" if self._overtime else self.bg)
        c.setAlphaF(1.0 if self._overtime else max(0.0, min(1.0, self.opacity)))
        return c

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = self._background_color()
        if self.fullscreen:
            p.fillRect(self.rect(), c)
        else:
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
            p.fillPath(path, c)
            p.setPen(QColor(255, 255, 255, 28))
            p.drawPath(path)
            self._paint_grip(p)
        p.end()

    def _paint_grip(self, p: QPainter) -> None:
        """右下角三条斜线，提示这里可以拖。"""
        pen = QPen(QColor(self.fg))
        pen.setWidth(2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        w, h = self.width(), self.height()
        for i in (0, 1, 2):
            d = GRIP - 7 - i * 5
            col = QColor(self.fg)
            col.setAlpha(90 - i * 22)
            pen.setColor(col)
            p.setPen(pen)
            p.drawLine(w - 7 - d, h - 7, w - 7, h - 7 - d)

    def _in_grip(self, pos: QPoint) -> bool:
        return (not self.fullscreen
                and pos.x() >= self.width() - GRIP
                and pos.y() >= self.height() - GRIP)

    def _keep_top(self) -> None:
        if not HAS_WIN32 or not self.isVisible() or self._menu_open:
            return
        try:
            win32gui.SetWindowPos(
                int(self.winId()), win32con.HWND_TOPMOST, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
            )
        except Exception:
            pass

    # ------------------------------------------------------------ 交互

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton or self.fullscreen:
            return
        pos = e.position().toPoint()
        if self._in_grip(pos):
            self._manual = True
            self._rs = (e.globalPosition().toPoint(), self.size())
            self.setCursor(Qt.SizeFDiagCursor)
            return
        self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e) -> None:
        pos = e.position().toPoint()
        if self._rs is not None:
            g0, s0 = self._rs
            d = e.globalPosition().toPoint() - g0
            self.resize(max(MIN_W, s0.width() + d.x()),
                        max(MIN_H, s0.height() + d.y()))
            return

        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            return

        if not self.fullscreen:
            self.setCursor(Qt.SizeFDiagCursor if self._in_grip(pos) else Qt.OpenHandCursor)

    def mouseReleaseEvent(self, _e) -> None:
        if self._rs is not None:
            self._rs = None
            self.sizeChanged.emit()
        if self._drag is not None:
            self._drag = None
            self._sync_screen_index()      # 拖到另一块屏后记住它
            self.sizeChanged.emit()

    def closeEvent(self, event) -> None:
        # 无边框 Tool 窗口仍可能被 Alt+F4 关闭；所有关闭入口统一验证管理口令。
        if not getattr(self, "_allow_close", False):
            event.ignore()
            self.exitRequested.emit()
            return
        super().closeEvent(event)

    def mouseDoubleClickEvent(self, _e) -> None:
        self.toggle_fullscreen()

    def wheelEvent(self, e) -> None:
        if self.fullscreen:
            return
        factor = 1.07 if e.angleDelta().y() > 0 else 1 / 1.07
        s = max(0.5, min(2.0, self.scale * factor))
        self._manual = True
        self.resize(int(BASE_W * s), int(BASE_H * s))
        self.clamp_to_screen()

    def popup_menu_at(self, global_point: QPoint) -> None:
        """按屏幕坐标弹右键菜单（原生钩子调用）。"""
        self.popup_quick_menu(global_point)

    def popup_menu_local(self, local_point: QPoint) -> None:
        self.popup_quick_menu(self.mapToGlobal(local_point))

    def popup_quick_menu(self, global_point: QPoint) -> None:
        """在窗口内部弹出菜单。

        原生 QMenu 在这个"不激活置顶工具窗"上根本建不出来（实测窗口都没创建），
        所以改成窗口内面板：跟着置顶窗一起显示，一定能看到。
        """
        quick = self.quick
        quick.clear()

        if self._standalone:
            quick.add_title("单机版")
            quick.add_item("toggle", "暂停" if self._running else "开始计时")
            quick.add_item("reset", "重置本场")
            quick.add_item("minutes", "设置本场时长…")
            quick.add_item("style", "显示设置…")
        else:
            quick.add_item("locked", "显示设置…（由主持台统一控制）", enabled=False)

        quick.add_title("窗口")
        quick.add_item("fullscreen", "窗口模式" if self.fullscreen else "全屏模式")
        if not self.fullscreen:
            quick.add_item("reset_size", "重置为默认大小")
            for label, w, h in (("小 170×82", 170, 82), ("中 322×127", 322, 127),
                                ("大 620×244", 620, 244), ("特大 900×354", 900, 354)):
                quick.add_item(f"size:{w}x{h}", f"尺寸 {label}")
        screens = self.screens()
        if len(screens) > 1:
            for i in range(len(screens)):
                mark = "● " if i == self.screen_index else "○ "
                quick.add_item(f"screen:{i}", f"{mark}{self.screen_label(i)}")

        quick.add_title("其他")
        quick.add_item("minimize", "最小化到托盘")
        quick.add_item("clickthrough", "取消鼠标穿透" if self.testAttribute(
            Qt.WA_TransparentForMouseEvents) else "开启鼠标穿透")
        quick.add_item("exit", "退出演讲端")

        # 贴着计时牌外侧弹（下/上由空间决定），不会压住置顶的计时牌
        quick.popup_beside(self.frameGeometry())

    def _quick_action(self, key: str) -> None:
        if key == "toggle":
            self.standaloneToggle.emit()
        elif key == "reset":
            self.standaloneReset.emit()
        elif key == "minutes":
            self.standaloneAskMinutes.emit()
        elif key == "style":
            self.standaloneStyle.emit()
        elif key == "fullscreen":
            self.toggle_fullscreen()
        elif key == "reset_size":
            self._manual = False
            self.reset_size()
            self.clamp_to_screen()
        elif key.startswith("size:"):
            _, size = key.split(":", 1)
            width, height = (int(v) for v in size.split("x"))
            self._manual = True
            self.resize(width, height)
            self.clamp_to_screen()
        elif key.startswith("screen:"):
            self.set_screen(int(key.split(":", 1)[1]))
        elif key == "minimize":
            self.minimizeRequested.emit()
        elif key == "clickthrough":
            self.setAttribute(Qt.WA_TransparentForMouseEvents,
                              not self.testAttribute(Qt.WA_TransparentForMouseEvents))
        elif key == "exit":
            self.exitRequested.emit()
        self.quick.hide()
        self._keep_top()

    def popup_menu_legacy(self, global_point: QPoint) -> None:
        """旧的 QMenu 入口，保留给需要原生菜单的场合。"""
        menu = self.build_menu()
        self._menu_open = True
        try:
            popup_menu(menu, global_point)
        finally:
            self._menu_open = False
            self._keep_top()

    def contextMenuEvent(self, e) -> None:
        """右键：弹窗口内菜单（原生 QMenu 在这个不激活工具窗上建不出来）。"""
        try:
            self.popup_quick_menu(e.globalPos())
        except Exception:
            import traceback

            from core import crashlog

            crashlog.write("menu", "弹出菜单失败：\n" + traceback.format_exc())

    def build_menu(self) -> QMenu:
        """右键菜单；单独成函数，便于测试直接检查菜单项。"""
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#1B2029;color:#DCE3EC;border:1px solid #2E3644;padding:6px;}"
            "QMenu::item{padding:6px 22px;border-radius:6px;}"
            "QMenu::item:selected{background:#2A3341;}"
        )
        # 单机版没有底部控制条，开始/暂停/重置/时长全在这个菜单里
        if self._standalone:
            run = QAction("暂停" if self._running else "开始计时", menu)
            run.triggered.connect(self.standaloneToggle.emit)
            menu.addAction(run)
            reset = QAction("重置本场", menu)
            reset.triggered.connect(self.standaloneReset.emit)
            menu.addAction(reset)
            duration = QAction("设置本场时长…", menu)
            duration.triggered.connect(self.standaloneAskMinutes.emit)
            menu.addAction(duration)
            style = QAction("显示设置…", menu)
            style.triggered.connect(self.standaloneStyle.emit)
            menu.addAction(style)
            menu.addSeparator()
        else:
            # 联机时外观由主持台统一下发，这里只留一个灰掉的说明
            locked = QAction("显示设置…（由主持台统一控制）", menu)
            locked.setEnabled(False)
            menu.addAction(locked)
            menu.addSeparator()

        act = QAction("窗口模式" if self.fullscreen else "全屏模式", menu)
        act.triggered.connect(self.toggle_fullscreen)
        menu.addAction(act)

        # 双屏现场：全屏铺哪块屏要能当场切换，否则投影上可能是空的
        screens = self.screens()
        if len(screens) > 1:
            sub = menu.addMenu("输出屏幕")
            for i in range(len(screens)):
                a = QAction(self.screen_label(i), sub)
                a.setCheckable(True)
                a.setChecked(i == self.screen_index)
                a.triggered.connect(lambda _c=False, k=i: self.set_screen(k))
                sub.addAction(a)

        if not self.fullscreen:
            reset = QAction("重置为默认大小", menu)
            reset.triggered.connect(self.reset_size)
            menu.addAction(reset)
            menu.addSeparator()
            for label, w, h in (("小  170×82（默认）", 170, 82),
                                ("中  322×127", 322, 127),
                                ("大  620×244", 620, 244),
                                ("特大 900×354", 900, 354)):
                a = QAction(label, menu)
                a.triggered.connect(
                    lambda _c=False, ww=w, hh=h: (setattr(self, "_manual", True),
                                                  self.resize(ww, hh),
                                                  self.clamp_to_screen())
                )
                menu.addAction(a)

        menu.addSeparator()
        minimize = QAction("最小化到后台（托盘恢复）", menu)
        minimize.triggered.connect(self.minimizeRequested.emit)
        menu.addAction(minimize)
        click = QAction("鼠标穿透（点击落到下层）", menu)
        click.setCheckable(True)
        click.setChecked(bool(self.testAttribute(Qt.WA_TransparentForMouseEvents)))
        click.triggered.connect(
            lambda on: self.setAttribute(Qt.WA_TransparentForMouseEvents, on)
        )
        menu.addAction(click)
        menu.addSeparator()
        quit_act = QAction("退出演讲端", menu)
        quit_act.triggered.connect(self.exitRequested.emit)
        menu.addAction(quit_act)
        return menu
