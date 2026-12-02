"""全局设置 —— 对齐 FlyClock 那套参数，但存在服务端，前端只读。

配置只有一个真源：后台控制端内存里的 Settings 对象。
演讲端、手机遥控页、网页后台都从 /api/state 拿这份数据渲染，所以改完立刻全场生效。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any


END_ACTIONS = {
    "keep": "保持放映",
    "exit": "退出放映",
    "black": "黑屏（任意键退出）",
}

FONT_CHOICES = [
    "Bahnschrift",
    "Consolas",
    "Microsoft YaHei UI",
    "SimHei",
    "Arial",
]


def _norm(name: str) -> str:
    """文件名归一化：去目录、去扩展名、小写、去空格。"""
    base = Path(str(name).replace("\\", "/")).name
    if "." in base:
        base = base.rsplit(".", 1)[0]
    return base.strip().lower().replace(" ", "")


@dataclass
class Settings:
    # ---- 时长
    default_minutes: float = 20.0
    file_durations: list[dict] = field(default_factory=list)   # [{"name": "xxx", "minutes": 20}]

    # ---- 控制
    count_up: bool = False               # False 倒计时 / True 正计时
    allow_pause: bool = True
    display_exit_salt: str = ""      # 退出/隐藏演讲端的管理口令，只有后台保存摘要
    display_exit_hash: str = ""
    auto_start_on_show: bool = True      # PPT 一开始放映就自动起表
    auto_pause_on_exit: bool = True      # PPT 退出全屏放映就自动暂停
    warn_before: float = 120.0           # 结束前多少秒提醒（0 = 不提醒）
    warn_sound: bool = False
    warn_sound_path: str = ""
    end_sound: bool = False
    end_sound_path: str = ""
    end_action: str = "keep"             # keep / exit / black

    # ---- 外观
    font_family: str = "Bahnschrift"
    fg_normal: str = "#F2F5F9"
    bg_normal: str = "#0E1117"
    fg_warn: str = "#FF6B5E"
    bg_warn: str = "#380806"
    warn_at_ratio: float = 0.08          # 剩余低于这个比例进警示态
    overtime_prefix: str = "-"           # 超时前缀，可空
    opacity: float = 0.88
    scale: float = 1.0
    show_page: bool = True
    show_next: bool = True
    show_name: bool = True

    # ---- 服务
    port: int = 8765

    # 版本号：每次改动 +1，客户端靠它判断要不要重绘
    rev: int = 0

    # ------------------------------------------------------------ 文件时长

    def match_file(self, filename: str) -> float | None:
        """按 PPT/PDF 文件名找时长。返回分钟数，没匹配到返回 None。

        匹配规则：双向包含，单字不匹配（避免 a 命中所有文件名）。
        """
        if not filename or not self.file_durations:
            return None
        target = _norm(filename)
        if not target:
            return None

        best: tuple[int, float] | None = None
        for row in self.file_durations:
            key = _norm(row.get("name", ""))
            if len(key) < 2:
                continue
            if key in target or target in key:
                score = len(key)
                try:
                    minutes = float(row.get("minutes", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if minutes <= 0:
                    continue
                if best is None or score > best[0]:
                    best = (score, minutes)
        return best[1] if best else None

    def set_file_duration(self, filename: str, minutes: float) -> None:
        """新增或更新一条文件时长（同名覆盖）。"""
        key = _norm(filename)
        if not key:
            return
        for row in self.file_durations:
            if _norm(row.get("name", "")) == key:
                row["minutes"] = float(minutes)
                return
        self.file_durations.append({"name": key, "minutes": float(minutes)})

    def drop_file_duration(self, filename: str) -> None:
        key = _norm(filename)
        self.file_durations = [
            r for r in self.file_durations if _norm(r.get("name", "")) != key
        ]

    # ------------------------------------------------------------ 配色

    def palette(self, level: str) -> dict[str, str]:
        """level 为 ok/warn/danger/over，统一给出前景/背景。"""
        if level == "ok":
            return {"fg": self.fg_normal, "bg": self.bg_normal}
        if level == "over":
            return {"fg": "#FFF4CE", "bg": "#B41420"}
        return {"fg": self.fg_warn, "bg": self.bg_warn}

    # ------------------------------------------------------------ 序列化

    def to_dict(self) -> dict[str, Any]:
        # 网页设置和演讲端接口不能拿到口令摘要/盐值。
        return {k: v for k, v in asdict(self).items()
                if k not in ("display_exit_salt", "display_exit_hash")}

    def storage_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        s = cls()
        s.update(data)
        return s

    def update(self, data: dict[str, Any]) -> None:
        """部分更新，带类型校正，坏数据忽略而不是抛异常。"""
        if not isinstance(data, dict):
            return
        for key, value in data.items():
            if not hasattr(self, key) or key.startswith("_") or key in ("display_exit_salt", "display_exit_hash"):
                continue
            default = getattr(self, key)
            try:
                if isinstance(default, bool):
                    if isinstance(value, str):
                        value = value.lower() in ("1", "true", "yes", "on")
                    setattr(self, key, bool(value))
                elif isinstance(default, (int, float)) and not isinstance(default, bool):
                    setattr(self, key, float(value))
                elif isinstance(default, list):
                    if isinstance(value, list):
                        setattr(self, key, value)
                elif isinstance(default, str):
                    setattr(self, key, str(value))
            except (TypeError, ValueError):
                continue

        # 业务约束
        self.default_minutes = max(0.5, min(600.0, self.default_minutes))
        self.warn_before = max(0.0, min(1800.0, self.warn_before))
        self.opacity = max(0.15, min(1.0, self.opacity))
        self.scale = max(0.5, min(3.0, self.scale))
        self.warn_at_ratio = max(0.02, min(0.5, self.warn_at_ratio))
        if self.end_action not in END_ACTIONS:
            self.end_action = "keep"
        self.port = int(max(1024, min(65535, self.port)))
        # 文件时长表清洗
        clean = []
        for row in self.file_durations:
            if not isinstance(row, dict):
                continue
            name = _norm(row.get("name", ""))
            try:
                minutes = float(row.get("minutes", 0) or 0)
            except (TypeError, ValueError):
                continue
            if name and minutes > 0:
                clean.append({"name": name, "minutes": round(minutes, 2)})
        self.file_durations = clean
        self.rev = int(self.rev) + 1

    # ------------------------------------------------------------ 落盘

    @classmethod
    def load(cls, path: Path) -> "Settings":
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                settings = cls.from_dict(data)
                if isinstance(data, dict):
                    settings.display_exit_salt = str(data.get("display_exit_salt") or "")
                    settings.display_exit_hash = str(data.get("display_exit_hash") or "")
                return settings
            except Exception:
                return cls()
        return cls()

    def save(self, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(self.storage_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as exc:              # noqa: BLE001
            print(f"[warn] 设置保存失败: {exc}")
