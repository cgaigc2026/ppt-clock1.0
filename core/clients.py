"""已连接客户端清单 —— 后台要能一眼看到"谁连着我、IP 是多少"。

服务端每收到一次请求就 touch 一下；演讲端按实例 ID、其他客户端按 (ip, role) 归并；
超过 TTL 没再出现就不再列出（演讲端 300ms 心跳一次，手机页 250ms 一次）。

role 由客户端自己带来（请求的 query 串或上报 body 里的 role），
没带就按请求路径猜。这样"演讲端 / 手机遥控 / 网页设置 / 浏览器显示"能分开看。
"""

from __future__ import annotations

import re
import threading
import time

# role -> 中文名。后端只认这些 key，前端显示中文。
ROLE_LABEL = {
    "display": "演讲端",
    "remote": "手机遥控",
    "admin": "网页设置",
    "web": "浏览器显示",
}

# 排序用：越靠前越"重要"，主持台先看到投屏那台
_ROLE_ORDER = {"display": 0, "web": 1, "remote": 2, "admin": 3}

TTL = 12.0          # 超过这么久没消息就当已断开


def role_label(role: str) -> str:
    return ROLE_LABEL.get(role, role or "未知")


def client_key(client_id: str, ip: str) -> str:
    """新版按安装实例 ID；旧版无 ID 时回退到 IP，保持兼容。"""
    client_id = str(client_id or "").lower()
    if re.fullmatch(r"[0-9a-f]{32}", client_id):
        return client_id
    return str(ip or "").strip()


class ClientBook:
    """线程安全的连接登记簿。HTTP 线程写，Qt 主线程读。"""

    def __init__(self, ttl: float = TTL) -> None:
        self.ttl = float(ttl)
        # 试用版只允许一台客户端（演讲端或手机遥控，二选一）
        self.single_client = False
        self._lock = threading.Lock()
        self._rows: dict[tuple[str, str], dict] = {}
        self._order = 0
        self._active_display: str = ""
        self._active_display_seen: float = 0.0
        self._active_display_ip: str = ""

    def display_allowed(self, ip: str, client_id: str = "") -> bool:
        """一个后台只接一个演讲端；断开超过 TTL 后允许另一台接替。"""
        ident = client_key(client_id, ip)
        now = time.monotonic()
        with self._lock:
            if self._active_display and now - self._active_display_seen > self.ttl:
                self._active_display = ""
            if self._active_display and self._active_display != ident:
                return False
            self._active_display = ident
            self._active_display_seen = now
            self._active_display_ip = ip
            return True

    def release_display(self, ip: str, client_id: str = "") -> bool:
        """仅当前演讲端可主动释放席位；断线仍由 TTL 兜底。"""
        ident = client_key(client_id, ip)
        with self._lock:
            if not self._active_display or self._active_display != ident or self._active_display_ip != ip:
                return False
            self._active_display = ""
            self._active_display_ip = ""
            self._active_display_seen = 0.0
            self._rows.pop((ident, "display"), None)
            return True

    def active_display_ip(self) -> str:
        with self._lock:
            if self._active_display and time.monotonic() - self._active_display_seen <= self.ttl:
                return self._active_display_ip
        return ""

    def is_active_display(self, ip: str, client_id: str = "") -> bool:
        with self._lock:
            return (bool(self._active_display)
                    and time.monotonic() - self._active_display_seen <= self.ttl
                    and self._active_display == client_key(client_id, ip))

    def touch(self, ip: str, role: str = "", name: str = "", ua: str = "",
              client_id: str = "", size: tuple[int, ...] | None = None) -> bool:
        ip = (ip or "").strip()
        if not ip:
            return False
        role = (role or "").strip().lower() or "remote"
        if role == "display" and not self.display_allowed(ip, client_id):
            return False
        if self.single_client:
            ident = client_key(client_id, ip) if role == "display" else ip
            with self._lock:
                now = time.monotonic()
                for (other_ident, other_role), other in self._rows.items():
                    if (other_ident, other_role) == (ident, role):
                        continue
                    if now - other.get("seen", 0) <= self.ttl:
                        return False
        now = time.monotonic()
        ident = client_key(client_id, ip) if role == "display" else ip
        key = (ident, role)
        with self._lock:
            row = self._rows.get(key)
            if row is None:
                self._order += 1
                row = {
                    "ip": ip,
                    "id": ident if role == "display" else "",
                    "role": role,
                    "name": "",
                    "ua": "",
                    "first": now,
                    "seen": now,
                    "_seq": self._order,
                }
                self._rows[key] = row
            row["seen"] = now
            row["ip"] = ip  # DHCP 换地址时仍识别为同一演讲端
            if name:
                row["name"] = str(name)[:40]
            if ua:
                row["ua"] = str(ua)[:120]
            if size and size[0] > 0 and size[1] > 0:
                row["win"] = [int(v) for v in size]
        return True

    def rows(self, ttl: float | None = None) -> list[dict]:
        """当前在线的一批，按角色优先级 + 最近活跃排序。"""
        limit = self.ttl if ttl is None else float(ttl)
        now = time.monotonic()
        with self._lock:
            alive = [dict(r) for r in self._rows.values() if now - r["seen"] <= limit
                     and (r["role"] != "display" or r["id"] == self._active_display)]
            # 顺手清掉早就断了的，避免长期运行时字典只增不减
            for key in [k for k, r in self._rows.items() if now - r["seen"] > 600]:
                self._rows.pop(key, None)

        for r in alive:
            r["role_label"] = role_label(r["role"])
            window = r.get("win")
            valid = isinstance(window, list) and len(window) >= 2
            r["win_label"] = f"{int(window[0])}×{int(window[1])}" if valid else ""
            r["win_pos"] = ([int(window[2]), int(window[3])]
                            if isinstance(window, list) and len(window) >= 4 else [])
            r["age"] = round(now - r["seen"], 1)
            r.pop("_seq", None)
            r.pop("first", None)
        alive.sort(key=lambda r: (_ROLE_ORDER.get(r["role"], 9), r["age"]))
        return alive

    def count(self, role: str | None = None) -> int:
        rows = self.rows()
        if role is None:
            return len(rows)
        return sum(1 for r in rows if r["role"] == role)

    def preferred_ip(self) -> str:
        """有演讲端在线就返回它的 IP —— 投屏那台的地址通常就是"现场地址"。"""
        rows = self.rows()
        for r in rows:
            if r["role"] == "display":
                return r["ip"]
        return rows[0]["ip"] if rows else ""
