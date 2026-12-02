"""后台控制端 —— 主持席跑这个。

它同时是整场的**唯一状态源**：
  * 起局域网服务（手机遥控页、网页设置后台、浏览器显示页）
  * 广播自己的地址，让演讲端自动发现
  * 读 PPT 放映状态，控制计时
  * 显示连进来的客户端 IP（演讲端 / 手机 / 网页后台）

演讲端只是"哑终端"，所有数字和样式都从这里推过去。
控制端自己不再画悬浮窗 —— 现场要么投屏用演讲端，要么手机看遥控页。
"""

from __future__ import annotations

import hashlib
import os
import hmac
import json
import secrets
import queue
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QAction
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMenu, QDialog, QStyle

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.timer_engine import TimerEngine, fmt            # noqa: E402
from core.clients import client_key                    # noqa: E402
from core.ppt_watcher import PptWatcher, HAS_WIN32       # noqa: E402
from core.remote_server import RemoteServer              # noqa: E402
from core.beacon import Beacon                           # noqa: E402
from core.settings import Settings                       # noqa: E402
from core import paths, sound, licensing, splash, crashlog  # noqa: E402
from core.report import UsageReporter                    # noqa: E402
from core import updater                                 # noqa: E402
from ui.control import ControlWindow                     # noqa: E402
from ui.dialogs import notice                             # noqa: E402
from ui.settings_dialog import SettingsDialog            # noqa: E402
from ui.activation_dialog import ActivationDialog        # noqa: E402

DATA = paths.data_dir()
CONFIG = DATA / "config.json"
SETTINGS_FILE = DATA / "settings.json"


def app_icon() -> QIcon:
    """窗口和托盘与 exe 使用同一枚蓝色控制台图标。"""
    path = paths.resource_dir() / "assets" / "control.ico"
    icon = QIcon(str(path))
    return icon if not icon.isNull() else QApplication.style().standardIcon(QStyle.SP_ComputerIcon)


class ControlApp:
    def __init__(self, argv: list[str]) -> None:
        self.qt = QApplication(argv)
        self._instance_guard = paths.acquire_single_instance("control")
        if self._instance_guard is None and os.environ.get(updater.RELAUNCH_ENV) == "1":
            # 更新后自动拉起时，旧进程可能还在退出，等它释放锁再继续。
            deadline = time.time() + 20
            while self._instance_guard is None and time.time() < deadline:
                time.sleep(0.4)
                self._instance_guard = paths.acquire_single_instance("control")
        if self._instance_guard is None:
            notice(None, "已经在运行", "计时后台已打开，请使用现有窗口或托盘图标。")
            raise SystemExit(0)
        self.qt.setApplicationName("计时后台控制端")
        self.qt.setWindowIcon(app_icon())
        self.qt.setQuitOnLastWindowClosed(False)

        # 激活门禁置于 HTTP 服务/广播/PPT watcher 之前，未激活不能启动功能。
        if not self._ensure_license():
            raise SystemExit(0)

        self.settings = Settings.load(SETTINGS_FILE)
        self.cfg = self._load_config()
        self.engine = TimerEngine(self.settings)
        self.engine.load(self.cfg)
        # 单端模式不继承旧版各演讲端的独立分钟数，统一使用本场配额。
        self.single_timer_mode = self.cfg.get("single_timer_mode", "ppt")
        if self.single_timer_mode not in ("ppt", "manual"):
            self.single_timer_mode = "ppt"
        self._migrate_to_global_duration()
        self._sync_engine_settings()

        self.watcher = PptWatcher(interval=0.4)
        self.watcher.start()

        # 演讲端也会上报它本机的 PPT 放映状态（PPT 常常放在接投影那台电脑上）。
        # 这里存最近一次上报，合并规则见 _merged_ppt。
        self._remote_ppt: dict | None = None  # 旧版演讲端兼容
        self._ppt_by_client: dict[str, dict] = {}

        self.queue: queue.Queue[tuple[str, dict]] = queue.Queue()

        self.win = ControlWindow(self.engine)
        self.win.set_always_on_top(bool(self.cfg.get("always_on_top", False)))
        self.win.topmost_changed.connect(self._on_topmost_changed)
        self.win.mutated.connect(self.refresh)
        self.win.settings_requested.connect(self.open_settings)
        self.win.update_requested.connect(lambda: self.release_checker.show())
        self.win.duration_changed.connect(self._on_duration_changed)
        self.win.client_command.connect(self._on_client_command)
        self.win.client_window.connect(self._on_client_window)
        self.win.selected_client_changed.connect(self.refresh)

        # 跨机通道：PPT 挂在投影那台（演讲端）时，翻页/黑屏/响铃得由它执行
        self._ppt_seq = 0
        self._ppt_cmd: dict | None = None
        self._window_cmd: dict | None = None
        self._window_seq = 0
        self._ppt_commands: list[dict] = []
        self._alert_seq = 0
        self._alert: dict | None = None
        self._display_control_challenges: dict[str, tuple[str, float]] = {}

        self.server = RemoteServer(
            int(self.settings.port),
            state_provider=lambda: self.engine.snapshot(),
            display_provider=self._display_for_client,
            settings_provider=lambda: self.settings.to_dict(),
            settings_sink=lambda data: self.queue.put(("_settings", data)),
            command_sink=lambda cmd, payload: self.queue.put((cmd, payload)),
            report_sink=lambda data: self.queue.put(("_ppt", data)),
            sound_provider=self._sound_file,
            display_control_provider=self._display_control,
            web_dir=paths.web_dir(),
        )
        ok = self.server.start()
        self.win.set_url(self.server.url, ok)
        if not ok:
            print(f"[warn] 服务启动失败: {self.server.error}")

        self.beacon = Beacon(self.server.port)
        self.beacon.start()

        self._build_tray()
        self.release_checker = paths.ReleaseChecker(self.tray, self.win)
        self.usage_reporter = UsageReporter()
        crashlog.install_qt()
        self._apply_license_limits()
        self.win.show()
        splash.close()
        self.win.set_duration(self.settings.default_minutes, notify=False)

        self._clients_key = ""
        self._clients_at = 0.0

        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)
        self.timer.start(50)
        self.license_timer = QTimer()
        self.license_timer.timeout.connect(self._check_license)
        self.license_timer.start(60_000)

    # ------------------------------------------------------------ 授权

    def _ensure_license(self) -> bool:
        ok, message, _ = licensing.installed_status()
        if ok:
            return True
        if message != "尚未激活":
            notice(None, "授权失效", message + "。请重新输入授权码。", kind="error")
        return ActivationDialog().exec() == QDialog.Accepted

    # ------------------------------------------------------------ 配置

    def _load_config(self) -> dict:
        if CONFIG.exists():
            try:
                return json.loads(CONFIG.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _migrate_to_global_duration(self) -> None:
        """老配置一次性迁移到"本场统一时长"。

        以前每位讲者都存着自己的分钟数（添加时默认 15 分），
        结果在设置里把缺省 20 改成 25 时，讲者的 15 分仍然优先，用户看着就是"不起作用"。
        现在统一口径：讲者分钟数 0 = 跟随本场时长，只有明确单独设过才生效。
        迁移只做一次，用 config 里的 global_duration 标记。
        """
        if self.cfg.get("global_duration"):
            return
        for sp in self.engine.speakers:
            sp.minutes = 0.0
        self.cfg["global_duration"] = True
        self.settings.save(SETTINGS_FILE)
        self._save_config()

    def _save_config(self) -> None:
        data = dict(self.cfg)
        data.update(self.engine.to_dict())
        data.pop("client_minutes", None)
        data.pop("client_modes", None)
        data["single_timer_mode"] = self.single_timer_mode
        data.pop("overlay_pos", None)
        try:
            CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:              # noqa: BLE001
            print(f"[warn] 配置保存失败: {exc}")
        self.settings.save(SETTINGS_FILE)

    # ------------------------------------------------------------ 设置

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.settings, self.win)
        dlg.saved.connect(self._on_settings_saved)
        dlg.follow_all.connect(self._clear_all_overrides)
        dlg.exec()

    def _clear_all_overrides(self) -> None:
        """把所有讲者的单独时长清掉，全体跟随本场时长。"""
        n = sum(1 for sp in self.engine.speakers if sp.minutes > 0)
        for sp in self.engine.speakers:
            sp.minutes = 0.0
        self.win.reload_list()
        self.refresh()
        self._say(f"已把 {n} 位讲者的单独时长清掉，全场统一按本场时长计时"
                  if n else "本来就是全场统一时长，无需改动")

    def _on_duration_changed(self, minutes: float) -> None:
        """主持台顶部改「本场时长」—— 立刻全场生效。"""
        self.settings.default_minutes = max(0.5, float(minutes))
        self.settings.rev += 1
        self.settings.save(SETTINGS_FILE)
        self.win.reload_list()
        self.refresh()
        own = [sp for sp in self.engine.speakers if sp.minutes > 0]
        tail = f"；{len(own)} 位讲者单独设过时长，未受影响" if own else ""
        self._say(f"本场时长已改为 {fmt(self.settings.default_minutes * 60)}{tail}")

    def _say(self, text: str) -> None:
        win = getattr(self, "win", None)
        if win is not None and hasattr(win, "lbl_status"):
            win.lbl_status.setText(text)

    def _on_settings_saved(self, data=None) -> None:
        # 设置窗改的是副本，必须把那份数据搬回这一个真源对象上，
        # 引擎、网页后台、演讲端读的都是这个对象，改完才会全场生效。
        if isinstance(data, dict):
            self.settings.update(data)
            if data.get("display_exit_salt") and data.get("display_exit_hash"):
                self.settings.display_exit_salt = data["display_exit_salt"]
                self.settings.display_exit_hash = data["display_exit_hash"]
        self.settings.save(SETTINGS_FILE)
        self._sync_engine_settings()
        if hasattr(self, "win"):
            self.win.set_duration(self.settings.default_minutes, notify=False)
            self.win.reload_list()
        self.refresh()

        own = [sp for sp in self.engine.speakers if sp.minutes > 0]
        tail = f"；{len(own)} 位讲者单独设过时长，未受影响" if own else ""
        self._say(f"设置已保存，本场时长 {fmt(self.settings.default_minutes * 60)}{tail}")

    def _sync_engine_settings(self) -> None:
        """设置里几个开关要落到引擎上，不然改了不生效。"""
        self.engine.auto_start_on_show = bool(self.settings.auto_start_on_show)
        self.engine.auto_pause_on_exit = bool(getattr(self.settings, "auto_pause_on_exit", True))

    # ------------------------------------------------------------ 唯一演讲端与本场共用计时引擎

    def _display_for_client(self, ident: str | None = None) -> dict:
        data = self._display_with_cmd()
        if ident:
            data["client_id"] = ident
        return data

    def _on_topmost_changed(self, enabled: bool) -> None:
        self.cfg["always_on_top"] = enabled
        self._save_config()

    def _on_client_command(self, ident: str, command: str, minutes: float) -> None:
        if ident not in {r["id"] for r in self.server.clients.rows() if r["role"] == "display"}:
            return
        engine = self.engine
        if command == "mode":
            self.single_timer_mode = "manual" if minutes else "ppt"
            engine._auto_paused = False
            engine._had_presenting = False
            self._save_config()
        elif command == "start":
            engine.start()
        elif command == "pause":
            engine.pause()
        elif command == "reset":
            engine.reset_current(hard=True)
        self._refresh_clients(force=True)
        self.refresh()

    # ------------------------------------------------------------ 跨机通道
    #
    # PPT 常常放在接投影那台（演讲端）上，而不是主持席。这时翻页、黑屏、
    # 提示音都得让演讲端去执行 —— 数据是它主动来拉的，所以指令和事件
    # 都塞进 /api/display 的返回里带过去，演讲端按 seq 去重，不会重复执行。

    def _on_client_window(self, ident: str, spec: dict) -> None:
        """主持台调整演讲端窗口：只认当前占席的那台。"""
        displays = {r["id"]: r for r in self.server.clients.rows() if r["role"] == "display"}
        row = displays.get(ident)
        if row is None:
            return
        self._window_seq = int(getattr(self, "_window_seq", 0)) + 1
        self._window_cmd = {
            "seq": self._window_seq,
            "w": int(spec.get("w") or 0),
            "h": int(spec.get("h") or 0),
            "pos": str(spec.get("pos") or ""),
            "x": spec.get("x"),
            "y": spec.get("y"),
            "screen": int(spec.get("screen", -1)),
            "at": time.monotonic(),
        }
        self.win.lbl_status.setText("已发送窗口调整指令给演讲端")

    def _display_with_cmd(self) -> dict:
        data = self.engine.display_payload()
        now = time.monotonic()
        self._ppt_commands = [c for c in self._ppt_commands if now - c["at"] < 3.0]
        if self._ppt_commands:
            data["ppt_cmds"] = [{"seq": c["seq"], "cmd": c["cmd"]}
                                for c in self._ppt_commands]
            data["ppt_cmd"] = data["ppt_cmds"][-1]  # 兼容旧演讲端
        window = getattr(self, "_window_cmd", None)
        if window and now - window["at"] < 5.0:
            data["window"] = {k: v for k, v in window.items() if k != "at"}
        a = self._alert
        if a and now - a["at"] < 3.0:
            data["alert"] = {"seq": a["seq"], "kind": a["kind"], "url": a["url"]}
        return data

    def _queue_ppt_cmd(self, cmd: str) -> None:
        self._ppt_seq += 1
        self._ppt_cmd = {"seq": self._ppt_seq, "cmd": cmd, "at": time.monotonic()}
        self._ppt_commands.append(self._ppt_cmd)

    def _local_ppt(self) -> bool:
        """本机检测到全屏放映时就在本机执行，避免同时翻动另一台电脑。"""
        return bool(self.watcher.presenting)

    def _slide_cmd(self, name: str) -> None:
        """翻页：本机在放映就翻本机，否则交给演讲端。"""
        if self._local_ppt():
            if name == "next":
                self.watcher.next_slide()
            else:
                self.watcher.prev_slide()
        else:
            self._queue_ppt_cmd(name)

    def _display_control(self, ident: str, payload: dict) -> dict:
        """退出/隐藏操作在后台验证；口令和摘要均不下发给演讲端。"""
        if not self.settings.display_exit_hash:
            return {"ok": False, "error": "请先在计时后台设置演讲端管理口令"}
        action = str(payload.get("action") or "")
        if action == "challenge":
            nonce = secrets.token_hex(16)
            self._display_control_challenges[ident] = (nonce, time.monotonic() + 60)
            return {"ok": True, "nonce": nonce, "salt": self.settings.display_exit_salt}
        if action not in ("minimize", "exit"):
            return {"ok": False, "error": "不支持的操作"}
        challenge = self._display_control_challenges.pop(ident, None)
        if not challenge or time.monotonic() > challenge[1]:
            return {"ok": False, "error": "验证已过期，请重试"}
        expected = hmac.new(bytes.fromhex(self.settings.display_exit_hash),
                            challenge[0].encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, str(payload.get("proof") or "")):
            return {"ok": False, "error": "管理口令不正确"}
        return {"ok": True}

    def _sound_file(self, kind: str):
        """给演讲端下载提示音 —— 音箱通常接在投影那台。"""
        st = self.settings
        path = st.warn_sound_path if kind == "warn" else st.end_sound_path
        if not path:
            return None
        try:
            p = Path(path).expanduser()
            if not p.is_file():
                return None
            data = p.read_bytes()
        except Exception:
            return None
        ctype = "audio/wav" if p.suffix.lower() == ".wav" else "audio/mpeg"
        return data, ctype

    def _fire_alert(self, kind: str, path: str) -> None:
        """提醒音：本机响一声，同时让演讲端也响（现场往往只开了投影那台的声音）。"""
        if path:
            sound.play(path)
            url = f"/api/sound?kind={kind}"
        else:
            sound.beep()
            url = ""
        self._alert_seq += 1
        self._alert = {
            "seq": self._alert_seq, "kind": kind, "url": url,
            "at": time.monotonic(),
        }

    # ------------------------------------------------------------ 托盘

    def open_logs(self) -> None:
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl
        from core import crashlog

        folder = crashlog.log_dir()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            notice(self.win, "日志目录", f"日志保存在：\n{folder}")

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(app_icon(), self.qt)
        self.tray.setToolTip("计时后台控制端")
        menu = QMenu()
        for text, fn in (
            ("显示主持台", self._restore_window),
            ("设置…", self.open_settings),
            ("授权信息…", self.show_license),
            ("检查更新 / 更新说明…", lambda: self.release_checker.show()),
            ("手机遥控地址", self.win._show_qr),
            ("诊断日志…", self.open_logs),
        ):
            a = QAction(text, menu)
            a.triggered.connect(fn)
            menu.addAction(a)
        menu.addSeparator()
        a_quit = QAction("退出", menu)
        a_quit.triggered.connect(self.quit)
        menu.addAction(a_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._restore_window() if reason == QSystemTrayIcon.DoubleClick else None
        )
        self.tray.show()

    def show_license(self) -> None:
        ok, message, info = licensing.installed_status()
        expiry = info.get("expires") if ok else None
        from PySide6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QPushButton
        dlg = QDialog(self.win)
        dlg.setWindowTitle("授权信息")
        dlg.setFixedWidth(420)
        dlg.setStyleSheet("""
            QDialog { background:#151A22; color:#E6EBF2; }
            QLabel { color:#E6EBF2; font:13px 'Microsoft YaHei UI'; }
            QLabel#heading { font-size:19px; font-weight:700; }
            QLabel#caption { color:#96A5B5; }
            QLabel#badge { color:#38D39F; font-weight:700; }
            QPushButton { background:#38D39F; color:#06231A; border:0;
                border-radius:7px; padding:9px 28px; font-weight:700; }
        """)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(28, 24, 28, 22)
        layout.setSpacing(14)
        title = QLabel("授权信息")
        title.setObjectName("heading")
        layout.addWidget(title)
        caption = QLabel(f"计时后台 · v{paths.APP_VERSION}  /  作者 cgagi.cn")
        caption.setObjectName("caption")
        layout.addWidget(caption)
        badge = QLabel("●  授权有效" if ok else "●  " + message)
        badge.setObjectName("badge")
        layout.addWidget(badge)
        layout.addWidget(QLabel("授权期限    " + (
            "永久有效" if ok and expiry is None else
            f"截至 {expiry}（含当天）" if ok else "无有效授权")))
        layout.addWidget(QLabel("剩余时长    " + (
            "永久有效" if ok and expiry is None else
            f"剩余 {licensing.remaining_days(expiry)} 天（含今天）" if ok else "—")))
        buttons = QHBoxLayout()
        buttons.addStretch()
        close = QPushButton("知道了")
        close.clicked.connect(dlg.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        dlg.exec()

    def _restore_window(self) -> None:
        self.win.showNormal()
        self.win.raise_()
        self.win.activateWindow()

    # ------------------------------------------------------------ 主循环

    def _apply_license_limits(self) -> None:
        """试用版：禁止导出、只允许一台客户端。"""
        trial = licensing.trial_active()
        self.win.apply_license_limits(trial)
        self.server.clients.single_client = trial

    def _check_license(self) -> None:
        ok, message, _ = licensing.installed_status()
        if ok:
            self._apply_license_limits()
            return
        self.timer.stop()
        self.server.stop()
        self.beacon.stop()
        self.watcher.stop()
        self.engine.pause()
        notice(self.win, "授权失效", message + "。请重新激活后重启后台。", kind="error")
        self.qt.quit()

    def _tick(self) -> None:
        self._drain_commands()
        presenting, page, total, source, fname = self._merged_ppt()
        self.engine.on_ppt_state(presenting, page, total, source, fname)
        # 后台和唯一演讲端使用同一引擎；PPT 只按当前模式决定是否自动启停。
        if self.single_timer_mode != "manual":
            moved = self.engine.ppt_exit_pause()
            if moved == "paused":
                self._say("PPT 已退出全屏放映，计时自动暂停（再放映会自动接着走）")
            elif moved == "resumed":
                self._say("PPT 恢复放映，计时继续")
            started = self.engine.maybe_autostart()
            if not started and presenting and not getattr(self, "_ppt_was_presenting", False):
                # 放映刚开始的上升沿：即使之前已经用过时间（比如刚从单机版切过来），
                # 也要把表接上，否则现场就是"PPT 在放、数字不动"。
                started = self.engine.autostart_for_new_show()
            if started:
                self.win.reload_list()
                self._say("PPT 开始放映，计时已自动开始")
        else:
            self.engine._had_presenting = False
        self._ppt_was_presenting = presenting
        self.engine.tick()
        self._handle_alert()
        self._refresh_clients()
        self.refresh()

    def _refresh_clients(self, force: bool = False) -> None:
        """刷新唯一演讲端的本场计时状态与在线 IP。"""
        now = time.monotonic()
        if not force and now - self._clients_at < 1.0:
            return
        self._clients_at = now
        rows = self.server.clients.rows()
        for row in rows:
            if row["role"] == "display":
                row["running"] = self.engine.running
                row["remaining_text"] = self.engine.display_payload()["text"]
                row["mode"] = self.single_timer_mode
                row["page"] = self.engine.page
                row["page_total"] = self.engine.page_total
        key = json.dumps(rows, sort_keys=True, ensure_ascii=False)
        if force or key != self._clients_key:
            self._clients_key = key
            self.win.set_clients(rows)

    def _merged_ppt(self) -> tuple[bool, int, int, str, str]:
        """合并两处 PPT 状态。

        PPT 可能放在主持席这台，也可能放在接投影那台（由演讲端上报）。
        规则：本机正在放映就信本机；本机没放映则采用演讲端 4 秒内的上报。
        两边都没放映就是没放映。
        """
        w = self.watcher
        if w.presenting:
            return w.presenting, w.page, w.total, w.source, w.filename

        r = None
        for row in self.server.clients.rows():
            if row["role"] == "display":
                r = (self._remote_ppt if row["id"] == row["ip"]
                     else self._ppt_by_client.get(row["id"]))
                break
        if r and time.monotonic() - float(r.get("_at", -99.0)) < 4.0:
            presenting = bool(r.get("presenting"))
            src = str(r.get("source") or "PPT")
            if presenting:
                src = f"{src}（演讲端）"
            return (
                presenting,
                int(r.get("page") or 0),
                int(r.get("total") or 0),
                src if presenting else "",
                str(r.get("file") or ""),
            )
        return w.presenting, w.page, w.total, w.source, w.filename

    def _handle_alert(self) -> None:
        alert = self.engine.check_alert()
        if not alert:
            return
        st = self.settings
        if alert == "warn":
            if st.warn_sound:
                self._fire_alert("warn", st.warn_sound_path)
            self.win.lbl_status.setText(f"提醒：还剩 {fmt(self.engine.remaining)}")
        elif alert == "end":
            if st.end_sound:
                self._fire_alert("end", st.end_sound_path)
            self.win.lbl_status.setText("本场计时结束")
            if st.end_action == "exit":
                self.watcher.goto_end()
                if not self._local_ppt():
                    self._queue_ppt_cmd("end")      # 放映机那台也要退出
            elif st.end_action == "black":
                self.watcher.blackout()
                if not self._local_ppt():
                    self._queue_ppt_cmd("black")

    def _drain_commands(self) -> None:
        touched_list = False
        changed_settings = False
        while True:
            try:
                cmd, payload = self.queue.get_nowait()
            except queue.Empty:
                break

            if cmd == "_settings":
                self.settings.update(payload)
                changed_settings = True
                continue

            if cmd == "_ppt":
                data = dict(payload)
                data["_at"] = time.monotonic()
                ident = client_key(data.get("id", ""), data.get("_client_ip", ""))
                if data.get("id") and ident != data.get("_client_ip", ""):
                    if self.server.clients.is_active_display(data.get("_client_ip", ""), ident):
                        self._ppt_by_client[ident] = data
                elif self.server.clients.is_active_display(data.get("_client_ip", ""), ""):
                    self._remote_ppt = data  # 仅已占席的旧版无 ID 演讲端可驱动本场
                continue

            e = self.engine
            if cmd == "toggle":
                # 关掉"允许手动暂停"后，只能继续不能停
                if self.settings.allow_pause or not e.running:
                    e.toggle()
            elif cmd == "start":
                e.start()
            elif cmd == "pause":
                if self.settings.allow_pause:
                    e.pause()
            elif cmd == "next":
                e.next_speaker()
                touched_list = True
            elif cmd == "prev":
                e.prev_speaker()
                touched_list = True
            elif cmd in ("add1", "add5", "sub1", "sub5"):
                e.adjust({"add1": 60, "add5": 300, "sub1": -60, "sub5": -300}[cmd])
                touched_list = True
            elif cmd == "set_minutes":
                sp = e.current
                if sp:
                    sp.minutes = max(0.0, float(payload.get("minutes", sp.minutes)))
                    touched_list = True
            elif cmd == "reset":
                if self.settings.allow_pause:
                    e.reset_current(hard=True)
            elif cmd == "next_slide":
                self._slide_cmd("next")
            elif cmd == "prev_slide":
                self._slide_cmd("prev")
            elif cmd == "speakers":
                e.set_speakers(payload.get("speakers") or [], payload.get("index"))
                touched_list = True
            elif cmd == "select":
                e.go(int(payload.get("index", 0)))
                touched_list = True

        if changed_settings:
            self.settings.save(SETTINGS_FILE)
            self._sync_engine_settings()
        if touched_list:
            self.win.reload_list()

    def refresh(self) -> None:
        self.win.update_view(self.engine.snapshot())

    # ------------------------------------------------------------ 退出

    def quit(self) -> None:
        self._save_config()
        self.watcher.stop()
        self.server.stop()
        self.beacon.stop()
        self.tray.hide()
        self.qt.quit()

    def run(self) -> int:
        try:
            return self.qt.exec()
        finally:
            self._save_config()


def main() -> int:
    from core import updater
    if updater.handle_relaunch_request(sys.argv):
        return 0
    crashlog.install("计时后台")
    updater.cleanup_old()
    control = ControlApp(sys.argv)
    control.qt.aboutToQuit.connect(control._save_config)
    return control.run()


if __name__ == "__main__":
    sys.exit(main())
