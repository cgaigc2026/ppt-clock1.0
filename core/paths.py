"""路径解析 —— 区分"只读资源"和"可写数据"。

打包成 onefile exe 后，程序解压在临时目录运行（sys._MEIPASS），
那个目录重启就没了，所以网页文件从那儿读，而配置必须写到 exe 旁边。
"""

from __future__ import annotations

import sys
import re
from pathlib import Path
from urllib.parse import urlsplit

APP_VERSION = "0.1.25"
RELEASE_URL = "https://www.cgagi.cn/api.php?action=ppt-release"


def parse_release(payload: object, installed_sha: str = "") -> dict | None:
    """只接受本站发布的双端升级包；异常、草稿和旧版本一律忽略。

    同版本重发：版本号相同但摘要和本机已安装的不一样时也算更新，
    这样发错了包、打了补丁都能直接覆盖，不必为了改一版而升号。
    """
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return None
    release = payload.get("release")
    if not isinstance(release, dict) or release.get("available") is not True:
        return None
    version = release.get("version")
    notes = release.get("notes")
    url = release.get("downloadUrl")
    digest = release.get("sha256")
    if not isinstance(version, str) or not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", version):
        return None
    current = tuple(map(int, APP_VERSION.split(".")))
    candidate = tuple(map(int, version.split(".")))
    same_version = candidate == current
    if candidate < current:
        return None
    if same_version and (not installed_sha or str(digest or "").lower() == installed_sha):
        return None
    if not isinstance(notes, str) or len(notes) > 3000:
        return None
    if not isinstance(url, str) or len(url) > 300:
        return None
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc != "www.cgagi.cn" or parsed.path != "/api.php"
            or parsed.fragment or not re.fullmatch(
                r"action=ppt-release-download&file=ppt-clock-[a-f0-9]{24}\.zip", parsed.query)):
        return None
    if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
        return None
    filename = parsed.query.rsplit("file=", 1)[-1]
    mirror = ("https://www.cgagi.cn/assets/works/uploads/license-admin.php"
              f"?action=download&file={filename}")
    return {"version": version, "notes": notes, "url": url, "mirror": mirror,
            "sha256": digest.lower(), "same_version": same_version}


class ReleaseChecker:
    """后台异步查询更新；网络故障不会影响计时或退出。"""

    def __init__(self, tray, window) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtNetwork import QNetworkAccessManager

        self.tray = tray
        self.window = window
        self.release: dict | None = None
        self._pending = False
        self.last_error = "尚未完成检查。"
        self.last_check_at = ""
        self._installing = False
        self._notified = ""
        self._show_when_ready = False
        self.manager = QNetworkAccessManager()
        self.timer = QTimer()
        self.timer.timeout.connect(self.check)
        self.timer.start(6 * 60 * 60 * 1000)
        QTimer.singleShot(10_000, self.check)

    def check(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtNetwork import QNetworkRequest

        if self._pending:
            return
        self._pending = True
        self.last_error = ""
        request = QNetworkRequest(QUrl(RELEASE_URL))
        request.setTransferTimeout(5000)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        reply = self.manager.get(request)
        reply.finished.connect(lambda: self._finished(reply))

    def _finished(self, reply) -> None:
        from PySide6.QtNetwork import QNetworkReply
        import time
        self._pending = False
        self.last_check_at = time.strftime("%Y-%m-%d %H:%M")
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                self.last_error = "网络暂不可用，未能检查更新。"
                return
            from PySide6.QtNetwork import QNetworkRequest
            if reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 200:
                self.last_error = "更新服务尚未就绪或返回异常。"
                return
            if reply.url().toString() != RELEASE_URL:
                self.last_error = "更新请求被重定向，已忽略。"
                return
            data = bytes(reply.readAll())
            if len(data) > 8192:
                self.last_error = "更新响应过大，已忽略。"
                return
            import json
            payload = json.loads(data)
            from core import updater
            release = parse_release(payload, updater.installed_sha())
            if release is None:
                if isinstance(payload, dict) and payload.get("ok") is True and isinstance(payload.get("release"), dict):
                    public = payload["release"]
                    if public == {"available": False} or (
                        public.get("available") is True and isinstance(public.get("version"), str)
                        and re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", public["version"])
                        and tuple(map(int, public["version"].split("."))) <= tuple(map(int, APP_VERSION.split(".")))
                    ):
                        self.release = None
                        return
                self.last_error = "更新响应无效，已忽略。"
                return
            self.release = release
            key = release["version"] + release.get("sha256", "")[:8]
            if self._notified != key:
                self._notified = key
                if release.get("same_version"):
                    self.tray.showMessage("PPT 计时器有修复包", "同版本发布了新的安装包，可从托盘查看并更新。")
                else:
                    self.tray.showMessage("PPT 计时器有新版", f"发现 {release['version']}，可从托盘查看更新说明并下载。")
        except (ValueError, TypeError, OSError):
            self.last_error = "更新响应解析失败。"
        finally:
            reply.deleteLater()
            if self._show_when_ready:
                self._show_when_ready = False
                from PySide6.QtCore import QTimer
                QTimer.singleShot(0, self._show_dialog)

    def show(self) -> None:
        if self._pending:
            self._show_when_ready = True
            return
        self._show_when_ready = True
        self.check()

    def _show_dialog(self) -> None:
        from ui.dialogs import CardDialog, notice

        if self.release is None:
            detail = self.last_error or "目前没有发现更高版本。"
            stamp = getattr(self, "last_check_at", "")
            if stamp:
                detail = f"{detail}\n\n最近检查：{stamp}"
            notice(self.window, "检查更新", f"当前版本 v{APP_VERSION}\n{detail}")
            return

        release = self.release
        same = bool(release.get("same_version"))
        card = CardDialog(
            self.window,
            title=(f"发现同版本修复包 v{release['version']}" if same
                   else f"发现新版本 v{release['version']}"),
            text=("版本号没变，但安装包已更新（修复或补丁），建议更新。"
                  if same else
                  f"当前版本 v{APP_VERSION}，可以直接在程序里更新，无需手动下载。"),
            meta="更新说明：\n" + (release["notes"] or "本次未填写更新说明")
                 + "\n\n更新过程约需一到两分钟，程序会自动重启；本场的授权与设置不会丢失。",
            kind="info",
        )
        install = card.add_button("立即更新", "ok", default=True)
        card.add_button("稍后", "ghost")
        card.center_on_parent()
        card.exec()

        if card.chosen() == install:
            self.install()

    # ------------------------------------------------------------ 程序内安装

    def install(self, resume: bool = True, use_mirror: bool = True) -> None:
        """下载 → 校验 → 替换 → 重启，全程不离开程序。

        支持「取消」和「断点续传」：取消时保留已下载的部分，下次点更新会带上
        Range 头接着下；如果服务器不支持 Range 或返回 200，就自动从头重来一次。
        """
        from PySide6.QtCore import QFile, QIODevice, QUrl
        from PySide6.QtNetwork import QNetworkRequest
        from ui.dialogs import ProgressCard, notice
        from core import updater

        if self.release is None or self._installing:
            return
        self._installing = True
        self._cancelled = False
        self._temp_path = updater.temp_package_path()
        self._resume_offset = 0
        self._use_mirror = bool(use_mirror and self.release.get("mirror"))

        offset = 0
        if resume and self._temp_path.exists():
            try:
                offset = self._temp_path.stat().st_size
            except OSError:
                offset = 0
        if offset <= 0:
            try:
                self._temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            offset = 0
        self._resume_offset = offset

        self._target = QFile(str(self._temp_path))
        mode = QIODevice.Append if offset else QIODevice.WriteOnly
        if not self._target.open(mode):
            self._installing = False
            notice(self.window, "无法写入临时文件", "请检查系统临时目录权限后重试。", kind="error")
            return

        self._card = ProgressCard(self.window, text="正在下载升级包，请稍候…")
        cancel_button = self._card.allow_cancel("取消更新")
        cancel_button.clicked.connect(self._cancel_download)
        self._card.center_on_parent()
        self._card.show()
        if offset:
            self._card.set_status(f"继续上次未完成的下载（已有 {offset / 1048576:.1f} MB）…")

        url = self.release["mirror"] if self._use_mirror else self.release["url"]
        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(120000)
        if offset:
            request.setRawHeader(b"Range", f"bytes={offset}-".encode())
        self._reply = self.manager.get(request)
        self._reply.readyRead.connect(self._on_ready_read)
        self._reply.downloadProgress.connect(self._on_progress)
        self._reply.finished.connect(self._on_download_finished)

    def _cancel_download(self) -> None:
        """只取消下载：已下载的部分留着，下次点更新接着下。"""
        self._cancelled = True
        reply = getattr(self, "_reply", None)
        if reply is not None:
            reply.abort()
        target = getattr(self, "_target", None)
        if target is not None:
            target.close()
        self._close_card()
        self._installing = False
        size = 0
        try:
            size = self._temp_path.stat().st_size
        except OSError:
            pass
        from ui.dialogs import notice

        notice(
            self.window, "已取消更新",
            f"已保留已下载的 {size / 1048576:.1f} MB，下次点「立即更新」会接着下载。",
            kind="info",
        )

    def _on_ready_read(self) -> None:
        if getattr(self, "_target", None) is not None:
            self._target.write(self._reply.readAll())

    def _on_progress(self, received: int, total: int) -> None:
        base = int(getattr(self, "_resume_offset", 0))
        if total > 0:
            done = base + received
            self._card.set_status(
                f"正在下载升级包… {done / 1048576:.1f} / {(base + total) / 1048576:.1f} MB",
                int(received * 100 / total),
            )

    def _close_card(self) -> None:
        card = getattr(self, "_card", None)
        if card is not None:
            card.finish()
            self._card = None

    def _on_download_finished(self) -> None:
        from PySide6.QtNetwork import QNetworkReply
        from ui.dialogs import notice
        from core import updater

        target = getattr(self, "_target", None)
        if target is not None:
            target.close()
        reply = self._reply
        if getattr(self, "_cancelled", False):
            reply.deleteLater()
            return
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                if getattr(self, "_use_mirror", False):
                    reply.deleteLater()
                    try:
                        self._temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    self._installing = False
                    self._close_card()
                    from PySide6.QtCore import QTimer as _QTimer
                    _QTimer.singleShot(0, lambda: self.install(resume=False, use_mirror=False))
                    return
                self._fail("下载失败，请检查网络后重试。")
                return
            from PySide6.QtNetwork import QNetworkRequest as _Req

            status = reply.attribute(_Req.HttpStatusCodeAttribute)
            if self._resume_offset and int(status or 0) == 200:
                # 服务器不支持断点续传，会把整包再发一次；直接丢弃重来，避免拼接成坏包
                reply.deleteLater()
                try:
                    self._temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                self._installing = False
                self._card.set_status("服务器不支持断点续传，正在从头重新下载…", 0)
                from PySide6.QtCore import QTimer as _QTimer
                _QTimer.singleShot(200, lambda: self.install(resume=False))
                return
            if getattr(self, "_card", None) is not None:
                self._card.hide_cancel()
            self._card.set_status("正在校验升级包…", 100)
            try:
                updater.verify_package(self._temp_path, self.release["sha256"])
            except updater.UpdateError as exc:
                self._fail(str(exc))
                return
            self._card.set_status("正在替换程序文件…", 100)
            try:
                names = updater.apply_package(self._temp_path)
            except updater.UpdateError as exc:
                self._fail(str(exc))
                return
            self._close_card()
            try:
                self._temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._installing = False
            self._notified = ""
            # 关键：先安排好延时重启，再让本进程退出。若先弹阻塞对话框，
            # 新进程会在旧进程还活着时启动，撞上单实例锁后自杀。
            restarted = updater.restart_later(delay=6)
            if restarted:
                from PySide6.QtCore import QTimer
                from PySide6.QtWidgets import QApplication
                from ui.dialogs import CardDialog

                card = CardDialog(
                    self.window,
                    title="更新完成",
                    text="已替换：" + "、".join(names)
                         + "\n\n程序将在 3 秒后自动重启，不需要手动打开。",
                    kind="ok",
                )
                card.add_button("立即重启", "ok", default=True)
                card.center_on_parent()
                card.show()
                self._done_card = card
                app = QApplication.instance()
                if app is not None:
                    card._buttons[0].clicked.connect(app.quit)
                    QTimer.singleShot(3000, app.quit)
            else:
                notice(
                    self.window,
                    "更新完成",
                    "已替换：" + "、".join(names) + "\n\n请手动重新打开程序以使用新版本。",
                    kind="ok",
                )
        finally:
            reply.deleteLater()
            self._reply = None

    def _fail(self, message: str) -> None:
        from ui.dialogs import notice
        from core import updater

        self._installing = False
        self._close_card()
        path = getattr(self, "_temp_path", None)
        if path is not None:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass
        notice(self.window, "更新失败", message, kind="error")


def acquire_single_instance(name: str):
    """Windows 命名互斥锁，持有句柄直到进程退出；其他系统回退 Qt 锁文件。"""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateMutexW
        create.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        create.restype = wintypes.HANDLE
        handle = create(None, False, "Local\\cgagi-ppt-clock-" + name)
        if not handle:
            raise OSError("创建单实例锁失败")
        if ctypes.get_last_error() == 183:
            kernel.CloseHandle(handle)
            return None
        return handle
    import tempfile
    from PySide6.QtCore import QLockFile
    lock = QLockFile(str(Path(tempfile.gettempdir()) / ("cgagi-ppt-clock-" + name + ".lock")))
    lock.setStaleLockTime(0)
    return lock if lock.tryLock(0) else None



def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """只读资源（web/ 下的 html）。"""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """可写数据（config.json / settings.json / display.json）。

    exe 放在 Program Files 之类不可写目录时，退到用户目录，避免一启动就报错。
    """
    base = Path(sys.executable).resolve().parent if is_frozen() else resource_dir()
    try:
        probe = base / ".write-test"
        probe.touch()
        probe.unlink()
        return base
    except Exception:
        fallback = Path.home() / ".ppt-timer"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def web_dir() -> Path:
    return resource_dir() / "web"
