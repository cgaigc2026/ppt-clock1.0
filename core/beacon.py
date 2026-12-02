"""局域网自动发现。

演讲端要连后台控制端，但不该让用户去查 IP。做法很土但很有效：
控制端每 2 秒往 8766 端口广播一句 "PPTTIMER1:<http端口>"，
演讲端绑在同一端口上听，收到就知道对方 IP，拼出地址。

不用 mDNS/Bonjour —— 那些在 Windows 上要额外服务，会议室电脑不一定有。
裸 UDP 广播零依赖、跨网段之外都通。
"""

from __future__ import annotations

import socket
import threading
import time

BEACON_PORT = 8766
MAGIC = "PPTTIMER1"


class Beacon:
    """控制端：定时广播自己在哪。"""

    def __init__(self, http_port: int, interval: float = 2.0) -> None:
        self.http_port = http_port
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="beacon", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        payload = f"{MAGIC}:{self.http_port}".encode()
        try:
            while not self._stop.is_set():
                for target in ("255.255.255.255", "<broadcast>"):
                    try:
                        sock.sendto(payload, (target, BEACON_PORT))
                        break
                    except OSError:
                        continue
                self._stop.wait(self.interval)
        finally:
            sock.close()


def discover(timeout: float = 5.0) -> str:
    """演讲端：听广播，返回 http://ip:port。超时返回空串。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("", BEACON_PORT))
    except OSError:
        sock.close()
        return ""
    sock.settimeout(0.5)
    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(256)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("utf-8", "ignore")
            if text.startswith(MAGIC + ":"):
                port = text.split(":", 1)[1].strip()
                if port.isdigit():
                    return f"http://{addr[0]}:{port}"
    finally:
        sock.close()
    return ""
