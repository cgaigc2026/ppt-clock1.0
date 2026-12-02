"""演讲端 —— 接投影那台电脑跑这个。

启动后直接显示连接状态并在局域网自动寻找后台；右键可手填地址。
拿到数据后本地插值计时（不然网络抖动会跳秒），每 300ms 跟服务器对一次表。

另外它自己也盯着本机的 PPT：
  * 放映开始 / 翻页 / 结束，把状态上报给后台
  * 后台据此自动起表（不用人到后台点"开始"）
  * 所以 PPT 放在接投影这台电脑上放，计时也能自己跑起来
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import socket
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import Qt, QPoint, QTimer, QUrl, QSize
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QAction
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QDialog, QInputDialog, QSystemTrayIcon, QMenu, QStyle,
)

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.beacon import discover              # noqa: E402
from core import paths, sound, splash, crashlog, licensing  # noqa: E402
from core.timer_engine import fmt             # noqa: E402
from core.ppt_watcher import PptWatcher, HAS_WIN32   # noqa: E402
from ui.display_window import DisplayWindow   # noqa: E402
from ui.dialogs import notice, prompt         # noqa: E402


def cfg_path() -> Path:
    """放 exe 旁边（绿色便携），不可写就退到用户目录。"""
    return paths.data_dir() / "display.json"


def load_cfg() -> dict:
    try:
        return json.loads(cfg_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_cfg(data: dict) -> None:
    try:
        cfg_path().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def acquire_primary_instance() -> object | None:
    """同目录仅首个进程使用持久 ID；后启动的进程使用临时 ID，不串计时。"""
    try:
        handle = (paths.data_dir() / "display-instance.lock").open("a+b")
        handle.seek(0)
        if not handle.read(1):
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except (OSError, ImportError):
        if "handle" in locals():
            handle.close()
        return None


def make_icon() -> QIcon:
    """窗口和托盘与 exe 使用同一枚珊瑚色投影倒计时图标。"""
    icon = QIcon(str(paths.resource_dir() / "assets" / "display.ico"))
    return icon if not icon.isNull() else QApplication.style().standardIcon(QStyle.SP_ComputerIcon)


class ConnectDialog(QDialog):
    """搜索/手填后台地址。搜到就自动关。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("连接后台控制端")
        self.setFixedSize(420, 210)
        self.setStyleSheet("""
            QDialog{background:#0E1015;}
            QWidget{color:#E6EBF2;font-family:"Microsoft YaHei UI";font-size:13px;}
            QLabel#t{font-size:15px;font-weight:700;}
            QLabel#s{color:#8B96A7;font-size:12px;}
            QLineEdit{background:#10151C;border:1px solid #2A3341;border-radius:8px;padding:8px 10px;}
            QPushButton{background:#1D242F;border:1px solid #2C3545;border-radius:8px;padding:8px 14px;}
            QPushButton#p{background:#38D39F;border-color:#38D39F;color:#06231A;font-weight:700;}
        """)
        self.result_url = ""
        self._found: str | None = None
        self._alive = True
        self._tries = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)

        self.title = QLabel("正在局域网搜索后台控制端…")
        self.title.setObjectName("t")
        lay.addWidget(self.title)

        self.sub = QLabel("请先在那台电脑上启动「后台控制端」，两边连同一个 WiFi / 交换机")
        self.sub.setObjectName("s")
        self.sub.setWordWrap(True)
        lay.addWidget(self.sub)

        row = QHBoxLayout()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("或手动输入  192.168.1.10:8765")
        row.addWidget(self.edit, 1)
        lay.addLayout(row)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_ok = QPushButton("连接")
        self.btn_ok.setObjectName("p")
        self.btn_ok.clicked.connect(self._manual)
        btns.addWidget(self.btn_ok)
        lay.addLayout(btns)
        self.edit.returnPressed.connect(self._manual)

        self._thread = threading.Thread(target=self._search_loop, daemon=True)
        self._thread.start()

        self._poll = QTimer(self)
        self._poll.timeout.connect(self._check)
        self._poll.start(200)

    def _search_loop(self) -> None:
        """一直找，直到搜到或者窗口关掉。

        以前只找一轮（6 秒）就放弃 —— 现场经常是先开演讲端再开后台，
        顺序一错就停在"请手动填地址"，只能重开。现在后台一上线就自动接上。
        """
        while self._alive:
            url = discover(timeout=4.0)
            if not self._alive:
                return
            if url:
                self._found = url
                return
            time.sleep(0.6)

    def _check(self) -> None:
        if self._found:
            self.result_url = self._found
            self.accept()
            return
        self._tries += 1
        if self._tries > 22 and self.title.text().startswith("正在"):
            self.title.setText("还在搜索后台控制端…")
            self.sub.setText(
                "请确认那台电脑已启动「后台控制端」、两边在同一网络。"
                "它一旦启动，这里会自动连上；也可以直接填地址。"
            )

    def _manual(self) -> None:
        text = self.edit.text().strip()
        if not text:
            return
        if not text.startswith("http"):
            text = "http://" + text
        self.result_url = text
        self.accept()

    def done(self, code: int) -> None:
        self._alive = False          # 让搜索线程尽快收手
        super().done(code)


class DisplayApp:
    def __init__(self, argv: list[str]) -> None:
        self.qt = QApplication(argv)
        crashlog.install_qt()
        self._single_guard = paths.acquire_single_instance("display")
        if self._single_guard is None:
            notice(None, "已经在运行", "这台电脑已打开演讲端，请使用现有计时牌。")
            raise SystemExit(0)
        self.qt.setApplicationName("演讲端计时")
        self.qt.setWindowIcon(make_icon())
        self.qt.setQuitOnLastWindowClosed(False)

        args = argv[1:]
        server = ""
        server_from_args = False
        fullscreen = "--fullscreen" in args
        screen_arg = ""
        for i, a in enumerate(args):
            if a == "--server" and i + 1 < len(args):
                server = args[i + 1]
                server_from_args = True
            elif a.startswith("--server="):
                server = a.split("=", 1)[1]
                server_from_args = True
            elif a == "--screen" and i + 1 < len(args):
                screen_arg = args[i + 1]
            elif a.startswith("--screen="):
                screen_arg = a.split("=", 1)[1]

        cfg = load_cfg()
        # 升级到紧凑计时牌时，只迁移一次旧窗口尺寸；之后保留用户新调的大小。
        if cfg.get("window_layout_version", 0) < 2:
            old_geo = cfg.get("geom")
            if isinstance(old_geo, list) and len(old_geo) == 4:
                cfg["geom"] = [old_geo[0], old_geo[1], 170, 82]
            cfg["window_layout_version"] = 2
        if not server:
            server = cfg.get("server", "")
        if not fullscreen:
            fullscreen = bool(cfg.get("fullscreen", False))

        # 屏幕编号对外 1 开始（屏幕上写着"显示器 1/2"），内部 0 开始
        screen_index = int(cfg.get("screen") or 0)
        if screen_arg:
            try:
                screen_index = max(0, int(screen_arg) - 1)
            except ValueError:
                pass

        # 后台尚未启动时也显示计时牌；不再用模态连接窗口挡住“正在连接”。
        searching = not bool(server)
        if searching:
            server = "http://127.0.0.1:8765"

        self.server = server.rstrip("/")
        self.cfg = dict(cfg)
        self.cfg["fullscreen"] = fullscreen
        if not searching:
            self.cfg["server"] = self.server

        # 让后台知道"这台是演讲端、叫什么名字"，后台据此显示连进来的 IP
        try:
            self.host = socket.gethostname() or ""
        except Exception:
            self.host = ""
        # 主实例使用安装目录持久 ID；同目录多开时其余进程各用临时 ID。
        self._instance_lock = acquire_primary_instance()
        saved_id = str(cfg.get("client_id") or "")
        if self._instance_lock:
            self.client_id = saved_id if len(saved_id) == 32 and all(c in "0123456789abcdef" for c in saved_id) else uuid.uuid4().hex
            self.cfg["client_id"] = self.client_id
        else:
            self.client_id = uuid.uuid4().hex
        self.tag = f"?role=display&id={self.client_id}" + (f"&name={quote(self.host)}" if self.host else "")

        # 存盘防抖：窗口一 show 就会触发 resize，所以这个定时器必须先建好
        self._save_timer = QTimer()
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._persist)

        from PySide6.QtGui import QGuiApplication
        screen_count = max(1, len(QGuiApplication.screens()))
        if screen_index >= screen_count:
            screen_index = 0          # 上次用的显示器已经拔掉了
        self.win = DisplayWindow(fullscreen=fullscreen, screen_index=screen_index)
        if not fullscreen:
            self.win.apply_geometry(self.cfg.get("geom"))
            pos = self.cfg.get("pos")
            if pos and len(pos) == 2 and not self.cfg.get("geom"):
                self.win.move(int(pos[0]), int(pos[1]))
        self.win.sizeChanged.connect(self._queue_save)

        # 右键菜单由 DisplayWindow.contextMenuEvent 处理（实测该事件可正常收到），
        # 不再挂原生钩子，避免同一次右键弹两次、释放事件误点到菜单第一项。
        self._refresh_tag()          # 窗口已就绪，补上尺寸参数
        self.win.minimizeRequested.connect(lambda: self._request_protected_action("minimize"))
        self.win.exitRequested.connect(lambda: self._request_protected_action("exit"))
        self._build_tray()
        self.release_checker = paths.ReleaseChecker(self.tray, self.win)
        self._show_connecting()
        self.win.show()
        splash.close()
        self._save_cfg()

        self.nam = QNetworkAccessManager()
        self.nam.finished.connect(self._on_reply)
        self._pending = False
        self._pending_reply: QNetworkReply | None = None
        self._pending_at = 0.0
        self._fails = 0
        self._connected = False
        self._occupied = False
        self._searching = searching
        self._manual_server = server_from_args or bool(cfg.get("manual_server", False))

        # 后台塞在显示数据里的事件（响铃 / 远程翻页），按 seq 去重
        self._alert_seq = 0
        self._cmd_seq = 0

        # 断线后自己重扫后台（后台重启、换 IP、换 WiFi 都能接上）
        self._rediscover_at = 0.0
        self._rediscover_thread: threading.Thread | None = None
        self._rediscover_result: str | None = None
        self._sound_busy = False

        # 本地插值用的基准
        self._base = 0.0
        self._base_ts = time.monotonic()
        self._running = False
        self._last_state: dict = {}
        self._last_ok = 0.0
        self._started_at = time.monotonic()
        self._count_up = False
        self._prefix = "-"
        self._quota = 0.0

        # 单机版：连不上主持台时自己计时
        self.mode = "client"
        self.engine = None
        self._standalone_timer = QTimer()
        self._standalone_timer.timeout.connect(self._standalone_tick)
        self._standalone_retry = QTimer()
        self._standalone_retry.timeout.connect(self._try_rediscover)
        self.win.standaloneToggle.connect(self._standalone_toggle)
        self.win.standaloneReset.connect(self._standalone_reset)
        self.win.standaloneMinutes.connect(self._standalone_set_minutes)
        self.win.standaloneAskMinutes.connect(self._standalone_ask_minutes)
        self.win.standaloneStyle.connect(self._standalone_style)
        QTimer.singleShot(6000, self._maybe_standalone)

        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)
        self.timer.start(100)          # 本地 10Hz 刷新
        self.poller = QTimer()
        self.poller.timeout.connect(self._fetch)
        self.poller.start(300)         # 300ms 对一次表
        QTimer.singleShot(50, self._fetch)
        if searching:
            QTimer.singleShot(100, self._try_rediscover)

        # 存盘防抖：拖动时不要每帧写文件
        self._save_timer.start(800)

        # 本机 PPT/PDF 跟随：放映一开就上报，后台据此自动起表
        self.watcher = PptWatcher(interval=0.35)
        self._ppt_key: tuple | None = None
        self._ppt_sent = 0.0
        if HAS_WIN32:
            self.watcher.start()
            self._ppt_timer = QTimer()
            self._ppt_timer.timeout.connect(self._report_ppt)
            self._ppt_timer.start(250)

    # ------------------------------------------------------------ 托盘与窗口

    def _reset_window_size(self) -> None:
        """万一被滚轮放大到看不全，从托盘一键回到默认大小。"""
        self.win._manual = False
        if self.mode == "standalone":
            self.win.remote_scale = 1.0      # 单机版没有主持台字号，回到基准
        self.win.reset_size()
        self.win.clamp_to_screen()
        self._persist()

    def _recenter_window(self) -> None:
        """救急：窗口被拖到屏幕外或换了显示器时，一键拉回来。"""
        from PySide6.QtGui import QGuiApplication
        from ui.display_window import centered_on_primary, rect_on_any_screen

        if not rect_on_any_screen(self.win.geometry(), threshold=0.35):
            self.win.setGeometry(centered_on_primary(self.win.geometry()))
        self.win.showNormal()
        self.win.show()
        self.win.raise_()
        self.win.activateWindow()

    def _open_logs(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from core import crashlog

        folder = crashlog.log_dir()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            notice(self.win, "日志目录", f"日志保存在：\n{folder}")

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_icon(), self.qt)
        self.tray.setToolTip("演讲端计时（双击恢复）")
        menu = QMenu()
        restore = QAction("显示计时牌", menu)
        restore.triggered.connect(self._restore_from_tray)
        menu.addAction(restore)
        update_action = QAction("检查更新 / 更新说明…", menu)
        update_action.triggered.connect(lambda: self.release_checker.show())
        menu.addAction(update_action)
        # 托盘里的单机版入口：窗口右键万一失灵（穿透、无焦点、被其它置顶盖住），
        # 从这里一样能设置时长、重置、开关计时。
        self.tray_run = QAction("开始计时", menu)
        self.tray_run.triggered.connect(self._standalone_toggle)
        menu.addAction(self.tray_run)
        self.tray_reset = QAction("重置本场", menu)
        self.tray_reset.triggered.connect(self._standalone_reset)
        menu.addAction(self.tray_reset)
        self.tray_duration = QAction("设置本场时长…", menu)
        self.tray_duration.triggered.connect(self._standalone_ask_minutes)
        menu.addAction(self.tray_duration)
        self.tray_size = QAction("重置为默认大小", menu)
        self.tray_size.triggered.connect(self._reset_window_size)
        menu.addAction(self.tray_size)
        self.tray_click = QAction("鼠标穿透计时牌", menu)
        self.tray_click.setCheckable(True)
        self.tray_click.setChecked(
            bool(self.win.testAttribute(Qt.WA_TransparentForMouseEvents)))
        # 穿透打开后窗口收不到右键，只能从这里关回去，否则就"再也点不动"了
        self.tray_click.toggled.connect(
            lambda on: self.win.setAttribute(Qt.WA_TransparentForMouseEvents, on))
        menu.addAction(self.tray_click)
        self.tray_style = QAction("显示设置…", menu)
        self.tray_style.triggered.connect(self._standalone_style)
        menu.addAction(self.tray_style)
        menu.addSeparator()
        center_action = QAction("把计时牌拉回主屏", menu)
        center_action.triggered.connect(self._recenter_window)
        menu.addAction(center_action)
        log_action = QAction("诊断日志…", menu)
        log_action.triggered.connect(self._open_logs)
        menu.addAction(log_action)
        version_action = QAction(f"版本 v{paths.APP_VERSION}", menu)
        version_action.setEnabled(False)
        menu.addAction(version_action)
        quit_action = QAction("退出演讲端", menu)
        quit_action.triggered.connect(lambda: self._request_protected_action("exit"))
        menu.addAction(quit_action)
        # 每次弹出前同步穿透状态（用户可能在计时牌右键里改过）
        menu.aboutToShow.connect(
            lambda: self.tray_click.setChecked(
                bool(self.win.testAttribute(Qt.WA_TransparentForMouseEvents)))
        )
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._restore_from_tray() if reason == QSystemTrayIcon.DoubleClick else None
        )
        self.tray.show()

    def _control_request(self, data: dict) -> dict:
        import urllib.request
        req = urllib.request.Request(self.server + "/api/display-control",
            data=json.dumps(dict(data, id=self.client_id)).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=2) as response:
            return json.loads(response.read().decode("utf-8"))

    def _request_protected_action(self, action: str) -> None:
        if not self._connected:
            if action == "exit":
                self._quit_from_tray()
            else:
                notice(self.win, "后台未连接", "后台未连接时不能最小化计时牌。")
            return
        code = prompt(
            self.win, "管理验证", "请输入计时后台设置的演讲端管理口令：",
            password=True, ok_text="验证")
        if code is None:
            return
        if not code:
            notice(self.win, "口令为空", "请输入演讲端管理口令。", kind="warn")
            return
        try:
            challenge = self._control_request({"action": "challenge"})
            if not challenge.get("ok"):
                raise ValueError(challenge.get("error") or "无法请求验证")
            key = hashlib.pbkdf2_hmac("sha256", code.encode("utf-8"),
                                      bytes.fromhex(challenge["salt"]), 200_000)
            proof = hmac.new(key, challenge["nonce"].encode("ascii"), hashlib.sha256).hexdigest()
            if action == "exit":
                # 先停心跳，再请求释放；否则应答前的新心跳可能重占席位。
                self.poller.stop()
                if hasattr(self, "_ppt_timer"):
                    self._ppt_timer.stop()
                if self._pending_reply is not None:
                    self._pending_reply.abort()
                    self._pending_reply = None
                    self._pending = False
            result = self._control_request({"action": action, "proof": proof})
            if not result.get("ok"):
                raise ValueError(result.get("error") or "验证失败")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if action == "exit" and not self.poller.isActive():
                self.poller.start(300)
                if hasattr(self, "_ppt_timer"):
                    self._ppt_timer.start(250)
            notice(self.win, "验证失败", str(exc), kind="error")
            return
        if action == "exit":
            self._quit_from_tray()
        else:
            self._minimize_to_tray()

    def _minimize_to_tray(self) -> None:
        self.win.hide()

    def _restore_from_tray(self) -> None:
        self.win.show()
        self.win.raise_()
        self.win.activateWindow()

    def _quit_from_tray(self) -> None:
        self.win._allow_close = True
        self.qt.quit()

    # ------------------------------------------------------------ 存盘

    def _save_cfg(self) -> None:
        # 同目录的临时副实例不能覆盖首实例的持久 ID / 窗口设置。
        if getattr(self, "_instance_lock", True):
            save_cfg(self.cfg)

    def _refresh_tag(self) -> None:
        """把当前窗口尺寸挂在上报参数里，主持台据此显示"演讲端窗口多大"。"""
        base = f"?role=display&id={self.client_id}"
        if self.host:
            base += f"&name={quote(self.host)}"
        window = getattr(self, "win", None)
        if window is None:
            self.tag = base
            return
        size = window.size()
        point = window.pos()
        self.tag = (base + f"&w={max(0, size.width())}&h={max(0, size.height())}"
                    + f"&x={int(point.x())}&y={int(point.y())}")

    def _queue_save(self) -> None:
        self._refresh_tag()
        self._save_timer.start(600)

    def _persist(self) -> None:
        self.cfg["screen"] = int(self.win.screen_index)
        if self.win.fullscreen:
            self.cfg["fullscreen"] = True
        else:
            self.cfg["fullscreen"] = False
            g = self.win.geometry()
            self.cfg["geom"] = [g.x(), g.y(), g.width(), g.height()]
        self._save_cfg()

    # ------------------------------------------------------------ PPT 上报

    def _report_ppt(self) -> None:
        """把本机放映状态推给后台。状态变了立刻发，没变 1.5 秒心跳一次。"""
        if self.mode == "standalone" or not self._connected or self._occupied:
            return
        w = self.watcher
        key = (bool(w.presenting), int(w.page), int(w.total), w.filename, w.source)
        if key[0] != getattr(self, "_logged_presenting", None):
            # 放映状态一变就记一笔：排查“为什么不自动开始”时能看出是没检测到还是没上报
            self._logged_presenting = key[0]
            crashlog.write("ppt", f"本机放映状态 → {'放映中' if key[0] else '已退出'}"
                                  f"（{w.source or '未知来源'} 第 {int(w.page)} 页）")
        now = time.monotonic()
        if key == self._ppt_key and now - self._ppt_sent < 1.5:
            return
        self._ppt_key = key
        self._ppt_sent = now
        body = json.dumps({
            "presenting": bool(w.presenting),
            "page": int(w.page),
            "total": int(w.total),
            "source": w.source or "",
            "file": w.filename or "",
            "role": "display",
            "id": self.client_id,
            "name": self.host,
        }, ensure_ascii=False).encode("utf-8")
        req = QNetworkRequest(QUrl(self.server + "/api/report"))
        req.setHeader(QNetworkRequest.ContentTypeHeader, "application/json")
        self.nam.post(req, body)

    # ------------------------------------------------------------ 网络

    def _fetch(self) -> None:
        now = time.monotonic()
        # 请求有可能永远不回来（防火墙 DROP、拔网线、后台卡死），
        # 不自己放行的话 _pending 一卡住，演讲端就再也不刷新了。
        if self._pending and now - self._pending_at > 2.5:
            self._pending = False
            expired_reply = self._pending_reply
            self._pending_reply = None
            if expired_reply is not None:
                expired_reply.abort()
            self._connected = False
            self._running = False
            self._show_connecting()
        if self._pending:
            return
        self._pending = True
        self._pending_at = now
        if self._connected and now - self._base_ts > 1.2:
            self._connected = False
            self._running = False
            self._show_connecting()
        req = QNetworkRequest(QUrl(self.server + "/api/display" + self.tag))
        req.setRawHeader(b"X-PPT-Client", b"2")
        req.setAttribute(QNetworkRequest.CacheLoadControlAttribute,
                         QNetworkRequest.AlwaysNetwork)
        try:
            req.setTransferTimeout(1500)      # 网络断掉时 1.5 秒就判失败
        except Exception:
            pass
        self._pending_reply = self.nam.get(req)

    def _on_reply(self, reply: QNetworkReply) -> None:
        is_current_reply = reply is getattr(self, "_pending_reply", None)
        path = reply.url().path()

        # 响铃文件下载：和显示数据走同一条回调，按路径分开处理
        if path == "/api/sound":
            self._on_sound(reply)
            return

        if path != "/api/display":
            reply.deleteLater()
            return

        # 更换后台或自动发现后，旧地址的迟到响应不能覆盖新连接。
        if reply.url().scheme() + "://" + reply.url().authority() != self.server:
            reply.deleteLater()
            return

        # 旧轮询超时或手动切换后的迟到响应不能中断当前请求。
        if not is_current_reply:
            reply.deleteLater()
            return
        if is_current_reply:
            self._pending_reply = None
        self._pending = False
        if reply.error() != QNetworkReply.NoError:
            occupied = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) == 409
            self._fails += 1
            reply.deleteLater()
            if occupied:
                self._occupied = True
                self._connected = False
                self._show_connecting()
                self.win.lbl_time.setText("演讲端已占用")
                self.win.lbl_time.setToolTip("一个后台只允许连接一个演讲端；请退出已连接的演讲端")
                return
            self._occupied = False
            self._connected = False
            self._running = False
            self._show_connecting()
            if self._fails >= 8:
                self._try_rediscover()
            return
        try:
            data = json.loads(bytes(reply.readAll()).decode("utf-8"))
        except (ValueError, UnicodeError, TypeError):
            reply.deleteLater()
            self._fails += 1
            self._connected = False
            self._running = False
            self._show_connecting()
            if self._fails >= 8:
                self._try_rediscover()
            return
        if not isinstance(data, dict) or "seconds" not in data:
            reply.deleteLater()
            self._fails += 1
            self._connected = False
            self._running = False
            self._show_connecting()
            if self._fails >= 8:
                self._try_rediscover()
            return
        reply.deleteLater()

        self._fails = 0
        self._occupied = False
        self.win.lbl_time.setToolTip("")
        self._searching = False
        if not self._connected:
            self._connected = True
            if self.mode == "standalone":
                self._leave_standalone()
        self._last_state = dict(data)
        self._last_ok = time.monotonic()
        self._base = float(data.get("seconds") or 0.0)
        self._base_ts = time.monotonic()
        self._running = bool(data.get("running"))
        self._count_up = bool(data.get("count_up"))
        self._prefix = data.get("overtime_prefix", "-")
        self._quota = float(data.get("quota") or 0.0)
        self._handle_signals(data)
        self._watch_jump(data.get("seconds"))
        self.win.apply(data)

    # ------------------------------------------------------------ 后台事件

    def _handle_signals(self, data: dict) -> None:
        """后台随显示数据一起下发的事件：响铃、远程翻页。

        这些都是"跨机"能力 —— PPT 和音箱通常在接投影那台，
        指令必须送到这儿执行，主持席点一下才有反应。
        """
        alert = data.get("alert") or {}
        seq = int(alert.get("seq") or 0)
        if seq > self._alert_seq:
            self._alert_seq = seq
            self._play_alert(str(alert.get("url") or ""))

        window = data.get("window") or {}
        wseq = int(window.get("seq") or 0)
        if wseq > getattr(self, "_window_seq", 0):
            self._window_seq = wseq
            self._apply_remote_window(window)

        commands = data.get("ppt_cmds")
        if not isinstance(commands, list):
            commands = [data.get("ppt_cmd") or {}]
        for cmd in commands:
            if not isinstance(cmd, dict):
                continue
            cseq = int(cmd.get("seq") or 0)
            if cseq <= self._cmd_seq:
                continue
            self._cmd_seq = cseq
            name = str(cmd.get("cmd") or "")
            if name == "next":
                self.watcher.next_slide()
            elif name == "prev":
                self.watcher.prev_slide()
            elif name == "end":
                self.watcher.goto_end()
            elif name == "black":
                self.watcher.blackout()

    def _beep(self) -> None:
        try:
            QApplication.beep()
        except Exception:
            pass

    def _apply_remote_window(self, spec: dict) -> None:
        """主持台远程指定演讲端的窗口尺寸与位置。"""
        from PySide6.QtGui import QGuiApplication

        screens = QGuiApplication.screens()
        pos_x = spec.get("x")
        pos_y = spec.get("y")
        exact = pos_x is not None and pos_y is not None

        index = int(spec.get("screen", -1))
        if 0 <= index < len(screens):
            # 给了精确坐标就不能让切屏顺手把窗口居中
            self.win.set_screen(index, recenter=not exact)
            self.cfg["screen"] = index

        width = int(spec.get("w") or 0)
        height = int(spec.get("h") or 0)
        if width > 0 and height > 0 and not self.win.fullscreen:
            self.win._manual = True
            self.win.resize(width, height)

        if exact and not self.win.fullscreen:
            self.win.move(int(pos_x), int(pos_y))

        where = str(spec.get("pos") or "")
        if where and not self.win.fullscreen and pos_x is None and pos_y is None:
            screen = screens[self.win.screen_index] if self.win.screen_index < len(screens) else QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                win = self.win
                left, top = area.left(), area.top()
                right = area.right() - win.width()
                bottom = area.bottom() - win.height()
                center_x = area.center().x() - win.width() // 2
                center_y = area.center().y() - win.height() // 2
                spots = {
                    "tl": (left, top), "t": (center_x, top), "tr": (right, top),
                    "l": (left, center_y), "c": (center_x, center_y), "r": (right, center_y),
                    "bl": (left, bottom), "b": (center_x, bottom), "br": (right, bottom),
                }
                spot = spots.get(where)
                if spot:
                    win.move(spot[0], spot[1])
        self.win.clamp_to_screen()
        self._persist()

    def _play_alert(self, url: str) -> None:
        """提醒音：投影这台通常才接音箱，声音必须在这儿响。"""
        if not url:
            self._beep()
            return
        separator = "&" if "?" in url else "?"
        req = QNetworkRequest(QUrl(self.server + url + separator + "id=" + self.client_id))
        req.setAttribute(QNetworkRequest.CacheLoadControlAttribute,
                         QNetworkRequest.AlwaysNetwork)
        try:
            req.setTransferTimeout(3000)
        except Exception:
            pass
        self.nam.get(req)

    def _on_sound(self, reply: QNetworkReply) -> None:
        if reply.error() != QNetworkReply.NoError:
            reply.deleteLater()
            self._beep()
            return
        blob = bytes(reply.readAll())
        reply.deleteLater()
        if not blob:
            self._beep()
            return
        try:
            import tempfile
            suffix = ".wav" if blob[:4] == b"RIFF" else ".mp3"
            handle = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
            handle.write(blob)
            handle.close()
            if not sound.play(handle.name):
                self._beep()
        except Exception:
            self._beep()

    # ------------------------------------------------------------ 自动重连

    def _change_server(self) -> None:
        """右键或托盘手填后台地址；取消输入时保持当前连接。"""
        initial = self.cfg.get("server", "")
        text = prompt(
            self.win, "更换后台地址", "后台地址（例如 192.168.1.10:8765）：",
            value=initial, ok_text="连接",
        )
        if text is None:
            return
        text = text.strip().rstrip("/")
        if not text:
            notice(self.win, "地址不能为空", "请输入后台电脑的 IP 地址和端口。", kind="warn")
            return
        if not text.startswith(("http://", "https://")):
            text = "http://" + text
        url = QUrl(text)
        if not url.isValid() or not url.host() or url.port() < 1:
            notice(self.win, "地址不正确", "请按 IP:端口 输入，例如 192.168.1.10:8765。", kind="warn")
            return
        self._rediscover_result = None
        # 待完成的旧地址搜索结果不能把手动指定的地址覆盖回去。
        self._manual_server = True
        self.cfg["manual_server"] = True
        self._rediscover_at = time.monotonic()
        self.server = text
        self.cfg["server"] = text
        self._save_cfg()
        self._fails = 0
        self._connected = False
        self._pending = False
        pending_reply = getattr(self, "_pending_reply", None)
        if pending_reply is not None:
            self._pending_reply = None
            pending_reply.abort()
        self._show_connecting()
        self._fetch()

    def _try_rediscover(self) -> None:
        """仅自动搜索模式扫描；用户手填地址时保持选择，不悄悄切回别处。"""
        if self._manual_server:
            return
        if self._rediscover_thread and self._rediscover_thread.is_alive():
            return
        now = time.monotonic()
        if now - self._rediscover_at < 6.0:
            return
        self._rediscover_at = now
        self._rediscover_result = None
        self._rediscover_thread = threading.Thread(
            target=self._rediscover_worker, name="rediscover", daemon=True
        )
        self._rediscover_thread.start()

    def _rediscover_worker(self) -> None:
        found = discover(timeout=4.0)
        if not self._manual_server:
            self._rediscover_result = found

    def _poll_rediscover(self) -> None:
        if getattr(self, "_manual_server", False):
            self._rediscover_result = None
            return
        url = self._rediscover_result
        if not url:
            return
        self._rediscover_result = None
        url = url.rstrip("/")
        if url == self.server:
            return
        self.server = url
        self._pending = False
        self.cfg["server"] = url
        self._save_cfg()
        self._fails = 0
        self._connected = False
        self._show_connecting()

    def _show_connecting(self) -> None:
        # 单机版下本地在走表，不能被“正在连接”冲掉显示
        if getattr(self, "mode", "client") == "standalone":
            return
        self.win.show_connecting()

    # ------------------------------------------------------------ 单机版

    def _check_dropped_connection(self) -> None:
        """连着的后台被关掉后，别一直杵在"正在连接"：接过时间自己走。"""
        if self.mode == "standalone":
            return
        now = time.monotonic()
        since = self._last_ok or getattr(self, "_started_at", 0.0)
        if not since:
            return
        if now - since < 6.0:
            return
        last = getattr(self, "_last_state", {}) or {}
        remaining = float(last.get("seconds") or last.get("remaining") or 0.0)
        running = bool(last.get("running"))
        self._enter_standalone(seed_remaining=remaining if remaining > 0 else None,
                               seed_running=running,
                               quiet=True)

    def _maybe_standalone(self) -> None:
        """启动 6 秒还连不上主持台，就自己当计时器用。"""
        if self.mode == "standalone" or self._connected:
            return
        try:
            self._enter_standalone()
        except Exception:                     # noqa: BLE001
            # 定时器里的异常不会弹窗，noconsole 下连报错都看不到，
            # 之前就是因为少 import 一个模块，单机版静默失效。
            import traceback

            crashlog.write("standalone", traceback.format_exc())

    def _enter_standalone(self, seed_remaining: float | None = None,
                          seed_running: bool = False, quiet: bool = False) -> None:
        if self.mode == "standalone":
            return
        ok, message, _info = licensing.installed_status()
        if not ok:
            from PySide6.QtWidgets import QDialog
            from ui.activation_dialog import ActivationDialog

            if ActivationDialog().exec() != QDialog.Accepted:
                notice(self.win, "未激活", "演讲端单机版也需要授权，请输入授权码后重试。", kind="warn")
                self.qt.quit()
                return

        from core.settings import Settings
        from core.timer_engine import Speaker, TimerEngine

        engine = TimerEngine(Settings())
        minutes = float(self.cfg.get("standalone_minutes") or engine.settings.default_minutes or 20)
        if seed_remaining is not None and seed_remaining > 0:
            # 接管断线前的现场：时长按剩余时间取整，已用时间补回去
            minutes = max(1.0, math.ceil(seed_remaining / 60.0))
        engine.speakers = [Speaker("单机计时", "", minutes)]
        engine.index = 0
        if seed_remaining is not None and seed_remaining > 0:
            engine.elapsed = max(0.0, minutes * 60.0 - float(seed_remaining))
        self.engine = engine
        self.mode = "standalone"
        self.win.set_standalone(True)
        self.tray.setToolTip("演讲端计时（单机版，未连接主持台）")
        for item in ("tray_run", "tray_reset", "tray_duration", "tray_style"):
            getattr(self, item, None) and getattr(self, item).setEnabled(True)
        self._solo_presenting = bool(getattr(getattr(self, "watcher", None), "presenting", False))
        self._solo_auto_paused = False
        self._standalone_timer.start(100)
        self._standalone_retry.start(15000)
        self._standalone_tick()
        if seed_running and not engine.running and engine.quota > 0:
            engine.start()
        if not quiet:
            self.tray.showMessage("演讲端已转入单机版", "未连接主持台，现在由本机自己计时。")

    def _leave_standalone(self) -> None:
        if self.mode != "standalone":
            return
        self._standalone_timer.stop()
        self._standalone_retry.stop()
        self.engine = None
        self.mode = "client"
        self.win.set_standalone(False)
        self.tray.setToolTip("演讲端计时（双击恢复）")
        for item in ("tray_run", "tray_reset", "tray_duration", "tray_style"):
            getattr(self, item, None) and getattr(self, item).setEnabled(False)

    def _watch_jump(self, seconds) -> None:
        """剩余时间突然变大（回到初始）就记一笔，便于定位是谁重置的。"""
        try:
            current = float(seconds or 0.0)
        except (TypeError, ValueError):
            return
        previous = getattr(self, "_shown_seconds", None)
        self._shown_seconds = current
        if (previous is not None and current - previous > 30.0
                and self.mode != "standalone"):
            crashlog.write(
                "jump",
                f"剩余时间从 {previous:.0f} 秒跳到 {current:.0f} 秒（模式 {self.mode}）",
            )

    def _standalone_tick(self) -> None:
        if self.mode != "standalone" or self.engine is None:
            return
        # 本机 PPT 退出时只暂停，绝不重置时间——现场最怕数字被清掉。
        presenting = bool(getattr(getattr(self, "watcher", None), "presenting", False))
        if presenting != getattr(self, "_solo_presenting", None):
            if presenting:
                # 单机版：每次进入放映都算新的一场，从头开始计时
                self._solo_presenting = True
                self.engine.pause(automatic=True)
                self.engine.reset_current(hard=True)
                self.engine.start()
            else:
                # 退出放映：停表并回到设定的时长，下次放映重新开始
                self._solo_presenting = False
                if self.engine.running:
                    self.engine.pause(automatic=True)
                self.engine.reset_current(hard=True)
        self.engine.tick()
        snap = self.engine.snapshot()
        snap.update(self._solo_style())      # 单机版用本机配色，不跟主持台
        self._watch_jump(snap.get("remaining"))
        self.win.apply(snap)
        running = bool(snap.get("running"))
        self.win.set_run_label(running)
        if getattr(self, "tray_run", None) is not None:
            self.tray_run.setText("暂停计时" if running else "开始计时")

    def _standalone_toggle(self) -> None:
        if self.engine is not None:
            self.engine.toggle()
            self._standalone_tick()

    def _standalone_reset(self) -> None:
        if self.engine is not None:
            self.engine.reset_current(hard=True)
            self._standalone_tick()

    def _standalone_style(self) -> None:
        """单机版显示设置：背景色、文字色、透明度。"""
        from ui.solo_style_dialog import SoloStyleDialog

        dialog = getattr(self, "_style_dialog", None)
        if dialog is not None and dialog.isVisible():
            dialog.raise_()
            dialog.activateWindow()
            return
        self._style_dialog = SoloStyleDialog(self.win, self._solo_style())
        self._style_dialog.changed.connect(self._apply_solo_style)
        self._style_dialog.show()

    def _solo_style(self) -> dict:
        return {
            "fg": self.cfg.get("solo_fg") or "#F2F5F9",
            "bg": self.cfg.get("solo_bg") or "#0E1117",
            "opacity": float(self.cfg.get("solo_opacity") or 0.88),
        }

    def _apply_solo_style(self, style: dict) -> None:
        self.cfg["solo_fg"] = style.get("fg")
        self.cfg["solo_bg"] = style.get("bg")
        self.cfg["solo_opacity"] = float(style.get("opacity") or 0.88)
        self._save_cfg()
        self.win.fg = self.cfg["solo_fg"]
        self.win.bg = self.cfg["solo_bg"]
        self.win.opacity = self.cfg["solo_opacity"]
        self.win.update()
        self._standalone_tick()

    def _standalone_ask_minutes(self) -> None:
        """单机版：右键菜单里设置本场时长。"""
        current = int(self.cfg.get("standalone_minutes") or 20)
        answer = prompt(self.win, "本场时长", "每位讲者多少分钟？（1-300）",
                        value=str(current), ok_text="确定")
        if answer is None:
            return
        try:
            minutes = int(float(str(answer).strip()))
        except ValueError:
            notice(self.win, "输入无效", "请填写 1 到 300 之间的分钟数。", kind="warn")
            return
        if not (1 <= minutes <= 300):
            notice(self.win, "输入无效", "请填写 1 到 300 之间的分钟数。", kind="warn")
            return
        self.win.standaloneMinutes.emit(minutes)

    def _standalone_set_minutes(self, value: int) -> None:
        self.cfg["standalone_minutes"] = int(value)
        self._save_cfg()
        if self.engine is not None:
            self.engine.speakers[0].minutes = float(value)
            if not self.engine.running:
                self.engine.reset_current(hard=True)
            self._standalone_tick()

    # ------------------------------------------------------------ 本地走表

    def _local_seconds(self) -> float:
        if not self._running:
            return self._base
        dt = time.monotonic() - self._base_ts
        return self._base + dt if self._count_up else self._base - dt

    def _tick(self) -> None:
        self._poll_rediscover()
        if not self._connected:
            self._check_dropped_connection()
            return
        if time.monotonic() - self._base_ts > 1.2:
            self._connected = False
            self._running = False
            self._show_connecting()
            return
        self.win.set_seconds(self._local_seconds(), self._prefix, self._count_up)

    def run(self) -> int:
        try:
            return self.qt.exec()
        finally:
            try:
                self.watcher.stop()
            except Exception:
                pass
            self._persist()


def main() -> int:
    from core import updater
    if updater.handle_relaunch_request(sys.argv):
        return 0
    crashlog.install("演讲端")
    updater.cleanup_old()
    return DisplayApp(sys.argv).run()


if __name__ == "__main__":
    sys.exit(main())
