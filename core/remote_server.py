"""局域网服务 —— 一个进程把后台、遥控、显示三条路都提供出去。

    GET  /               手机遥控页
    GET  /admin          服务器端设置页（改时长、外观、控制项）
    GET  /display        浏览器当显示端（零安装，应急用）
    GET  /api/state      主持台/遥控页要的状态（附带在线客户端清单）
    GET  /api/display    演讲端要的显示数据（数字+颜色+字体）
    GET  /api/settings   当前设置
    GET  /api/clients    在线客户端（IP / 角色 / 最后活跃）
    GET  /api/sound      提示音文件（演讲端播放，投影那台才有音箱）
    POST /api/settings   改设置（部分更新）
    POST /api/cmd        下发指令
    POST /api/report     演讲端上报本机 PPT 放映状态（放映/页码/文件名）
    POST /api/display-control 验证演讲端退出时同步释放席位

指令和设置都只入队，真正执行在 Qt 主线程，避免多线程改状态。
"""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from core.clients import ClientBook, client_key


def local_ip() -> str:
    """拿到本机在局域网里的地址（不真的发包）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("223.5.5.5", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


class RemoteServer:
    def __init__(
        self,
        port: int,
        state_provider: Callable[[], dict],
        command_sink: Callable[[str, dict], None],
        display_provider: Callable[..., dict] | None = None,
        settings_provider: Callable[[], dict] | None = None,
        settings_sink: Callable[[dict], None] | None = None,
        web_dir: Path | None = None,
        report_sink: Callable[[dict], None] | None = None,
        sound_provider: Callable[[str], tuple[bytes, str] | None] | None = None,
        display_control_provider: Callable[[str, dict], dict] | None = None,
    ) -> None:
        self.port = port
        self._state = state_provider
        self._display = display_provider or state_provider
        self._settings = settings_provider or (lambda: {})
        self._settings_sink = settings_sink or (lambda _d: None)
        self._report_sink = report_sink or (lambda _d: None)
        self._sound = sound_provider or (lambda _k: None)
        self._display_control = display_control_provider or (lambda _ident, _data: {"ok": False})
        self._sink = command_sink
        self._web = web_dir or Path("web")
        self._pages: dict[str, str] = {}
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.clients = ClientBook()      # 谁连着我（IP / 角色 / 最后活跃）
        self.error = ""

    # ------------------------------------------------------------ 启停

    def _load_pages(self) -> None:
        for route, filename in (
            ("/", "remote.html"),
            ("/m", "remote.html"),
            ("/admin", "admin.html"),
            ("/display", "display.html"),
        ):
            path = self._web / filename
            try:
                self._pages[route] = path.read_text(encoding="utf-8")
            except Exception as exc:          # noqa: BLE001
                self._pages[route] = f"<h1>{filename} 缺失</h1><pre>{exc}</pre>"

    def start(self) -> bool:
        self._load_pages()
        handler = self._make_handler()
        last_exc = None
        for port in range(self.port, self.port + 12):
            try:
                self._httpd = ThreadingHTTPServer(("0.0.0.0", port), handler)
                self.port = port
                break
            except OSError as exc:
                last_exc = exc
                self._httpd = None
        if not self._httpd:
            self.error = f"端口被占用: {last_exc}"
            return False

        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="remote-http", daemon=True
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._httpd:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass

    @property
    def url(self) -> str:
        return f"http://{local_ip()}:{self.port}"

    # ------------------------------------------------------------ handler

    def _make_handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args) -> None:
                pass

            def _send(self, code: int, body: bytes, ctype: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass

            def _json(self, obj: Any, code: int = 200) -> None:
                self._send(
                    code,
                    json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                    "application/json; charset=utf-8",
                )

            def _read_json(self) -> dict:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    raw = self.rfile.read(length) if length else b"{}"
                    data = json.loads(raw.decode("utf-8") or "{}")
                    return data if isinstance(data, dict) else {}
                except Exception:
                    return {}

            def _touch(self, default_role: str = "") -> bool:
                """登记这次请求的来源；返回 False 表示被拒（试用版只允许一台）。"""
                q = parse_qs(urlparse(self.path).query)
                role = (q.get("role", [""])[0] or default_role or "").strip().lower()
                name = q.get("name", [""])[0]
                ident = q.get("id", [""])[0]
                ua = self.headers.get("User-Agent") or ""
                size = None
                try:
                    width = int(q.get("w", [0])[0] or 0)
                    height = int(q.get("h", [0])[0] or 0)
                    if width > 0 and height > 0:
                        size = (width, height,
                                int(q.get("x", [0])[0] or 0),
                                int(q.get("y", [0])[0] or 0))
                except (TypeError, ValueError):
                    size = None
                try:
                    return srv.clients.touch(self.client_address[0], role, name, ua, ident, size)
                except Exception:
                    return True

            def do_GET(self) -> None:
                path = urlparse(self.path).path
                if path in srv._pages:
                    self._touch({
                        "/admin": "admin",
                        "/display": "web",
                    }.get(path, "remote"))
                    self._send(200, srv._pages[path].encode("utf-8"),
                               "text/html; charset=utf-8")
                elif path in ("/api/state", "/api/display", "/api/settings"):
                    if path == "/api/display":
                        q = parse_qs(urlparse(self.path).query)
                        role = (q.get("role", [""])[0] or "").lower()
                        if (role == "display" or self.headers.get("X-PPT-Client") == "2") and not srv.clients.display_allowed(
                            self.client_address[0], q.get("id", [""])[0]
                        ):
                            self._json({"error": "本后台已连接一个演讲端，请先退出该演讲端后再连接"}, 409)
                            return
                    if not self._touch():
                        self._json({"error": "试用版只能连接一台客户端，请关闭其他设备后再试"}, 409)
                        return
                    fn = {
                        "/api/state": srv._state,
                        "/api/display": srv._display,
                        "/api/settings": srv._settings,
                    }[path]
                    try:
                        if path == "/api/display" and self.headers.get("X-PPT-Client") == "2":
                            q = parse_qs(urlparse(self.path).query)
                            ident = client_key(q.get("id", [""])[0], self.client_address[0])
                            data = fn(ident)
                        else:
                            data = fn()
                        if path == "/api/state":
                            # 状态里带一份在线客户端，主持台和网页后台都不用另发请求
                            data = dict(data)
                            data["clients"] = srv.clients.rows()
                        self._json(data)
                    except Exception as exc:      # noqa: BLE001
                        self._json({"error": str(exc)}, 500)
                elif path == "/api/clients":
                    self._touch()
                    self._json({"clients": srv.clients.rows()})
                elif path == "/api/sound":
                    # 只有当前演讲端可取提示音，避免另一台在同局域网跟着播放。
                    q = parse_qs(urlparse(self.path).query)
                    if not srv.clients.is_active_display(self.client_address[0], q.get("id", [""])[0]):
                        self._json({"error": "不是已连接的演讲端"}, 409)
                        return
                    kind = (q.get("kind", ["warn"])[0] or "warn").lower()
                    try:
                        blob = srv._sound(kind)
                    except Exception:
                        blob = None
                    if not blob:
                        self._send(404, b"", "audio/wav")
                    else:
                        data, ctype = blob
                        self._send(200, data, ctype)
                elif path == "/favicon.ico":
                    self._send(204, b"", "image/x-icon")
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self) -> None:
                path = urlparse(self.path).path
                payload = self._read_json()

                if path == "/api/settings":
                    self._touch("admin")
                    srv._settings_sink(payload)
                    self._json({"ok": True})
                    return

                if path == "/api/display-control":
                    ident = str(payload.get("id") or "")
                    if not srv.clients.is_active_display(self.client_address[0], ident):
                        self._json({"ok": False, "error": "不是当前演讲端"}, 409)
                        return
                    result = srv._display_control(ident, payload)
                    if result.get("ok") and payload.get("action") == "exit":
                        # 先释放再应答：客户端收到成功时新演讲端即可接入。
                        srv.clients.release_display(self.client_address[0], ident)
                    self._json(result)
                    return

                if path == "/api/report":
                    # 演讲端心跳：顺便把 IP 登记下来，后台就能看到投屏那台的地址
                    role = "display"  # 上报接口只供演讲端；不能伪装 remote 绕过单端席位
                    if not srv.clients.display_allowed(
                        self.client_address[0], str(payload.get("id") or "")
                    ):
                        self._json({"error": "本后台已连接一个演讲端"}, 409)
                        return
                    try:
                        srv.clients.touch(self.client_address[0], role,
                                          str(payload.get("name") or ""),
                                          self.headers.get("User-Agent") or "",
                                          str(payload.get("id") or ""))
                    except Exception:
                        pass
                    # 上面已登记真实 ID；再按 URL（无 id）登记会出现同 IP 的幽灵演讲端。
                    payload["role"] = role
                    payload["_client_ip"] = self.client_address[0]
                    srv._report_sink(payload)
                    self._json({"ok": True})
                    return

                if path != "/api/cmd":
                    self._json({"error": "not found"}, 404)
                    return

                cmd = str(payload.get("cmd", ""))
                if not cmd:
                    self._json({"ok": False, "error": "empty cmd"}, 400)
                    return
                self._touch(str(payload.get("role") or "remote"))
                srv._sink(cmd, payload)
                self._json({"ok": True})

        return Handler
