"""计时引擎 —— 纯逻辑，不依赖任何界面。

设计要点：
* 时间只在这里累加，界面只负责显示快照，避免多处各自计时导致漂移。
* elapsed 是"当前讲者已用秒数"，永不回退（除了 reset）。
* quota 由讲者 minutes 派生，加时/减时直接改 minutes，所以会跟着存档。
"""

from __future__ import annotations

import re

import math
import time
from dataclasses import dataclass, field, asdict
from typing import Any


# ---------------------------------------------------------------- 讲者

@dataclass
class Speaker:
    name: str
    title: str = ""
    minutes: float = 15.0
    actual: float = 0.0          # 实际用时（秒），讲完时落账
    done: bool = False

    @property
    def quota(self) -> float:
        return max(0.0, float(self.minutes) * 60.0)


# ---------------------------------------------------------------- 工具

def fmt(seconds: float, sign: bool = False) -> str:
    """把秒格式化成 MM:SS 或 H:MM:SS。

    倒计时用 ceil，保证 14:59.2 显示成 15:00 而不是 14:59。
    """
    neg = seconds < 0
    total = int(math.ceil(abs(seconds) - 1e-9))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    body = f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
    if neg:
        return "-" + body
    if sign:
        return "+" + body
    return body


def countdown_text(seconds: float, overtime_prefix: str = "-") -> str:
    """零点后的首个不足一秒仍显示 00:00，避免 00:01 直接跳 -00:01。"""
    if -1.0 < seconds <= 0:
        return "00:00"
    if seconds < 0:
        # 超时按「已完整经过的秒数」显示；ceil 会让 -1.01 直接跳成 -00:02。
        return f"{overtime_prefix}{fmt(math.floor(-seconds + 1e-9))}"
    return fmt(seconds)


def warn_level(remaining: float, quota: float) -> str:
    """返回 ok / warn / danger / over —— 供界面决定配色。"""
    if remaining <= -1.0:
        return "over"
    if remaining <= 0:
        return "danger"
    if quota <= 0:
        return "ok"
    ratio = remaining / quota
    if ratio <= 0.08:
        return "danger"
    if ratio <= 0.2 or remaining <= 60:
        return "warn"
    return "ok"


# ---------------------------------------------------------------- 引擎

def parse_speakers(text: str) -> list["Speaker"]:
    """把粘贴的名单解析成讲者。

    支持三种来源，按优先级判断分隔符：
      * Excel / Word 表格粘贴（Tab 分隔）
      * 手写竖线：张主任 | 子宫内膜异位症 | 25
      * 逗号：张主任, 子宫内膜异位症, 25

    首列是纯数字时视为序号自动跳过；表头行（姓名/讲者/序号）也跳过。
    分钟留空或不是数字时按 0 处理，即跟随本场时长。
    """
    speakers: list[Speaker] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if "\t" in line:
            parts = line.split("\t")
        elif "|" in line or "｜" in line:
            parts = line.replace("｜", "|").split("|")
        elif "," in line or "，" in line:
            parts = line.replace("，", ",").split(",")
        else:
            parts = [line]
        parts = [part.strip() for part in parts if part.strip() != ""] or [""]
        if parts[0].isdigit() and len(parts) > 1:
            parts = parts[1:]
        name = parts[0]
        if not name or name in ("姓名", "讲者", "讲者姓名", "序号"):
            continue
        title = parts[1] if len(parts) > 1 else ""
        minutes = 0.0
        if len(parts) == 2 and re.fullmatch(r"\d+(?:\.\d+)?\s*(?:分钟|分)?", title or ""):
            # 「孙博士 | 30 分钟」这种两列写法：第二列是时长，不是课题
            title = ""
            minutes = float(re.match(r"\d+(?:\.\d+)?", parts[1]).group())
        elif len(parts) > 2 and parts[2]:
            try:
                minutes = float(re.sub(r"[^\d.]", "", parts[2]) or 0)
            except ValueError:
                minutes = 0.0
        speakers.append(Speaker(name=name, title=title, minutes=minutes))
    return speakers


class TimerEngine:
    def __init__(self, settings=None) -> None:
        self.settings = settings
        self.speakers: list[Speaker] = []
        self.index: int = 0
        self.elapsed: float = 0.0
        self.running: bool = False
        self._last: float = 0.0

        # PPT 侧信息（由 watcher 写入）
        self.page: int = 0
        self.page_total: int = 0
        self.presenting: bool = False
        self.ppt_source: str = ""          # "PowerPoint" / "WPS" / ""
        self.ppt_file: str = ""            # 当前打开的 PPT 文件名，用于匹配时长表
        self.page_marks: list[float] = []  # 每页用时

        # PPT 退出放映自动暂停
        self._had_presenting: bool = False   # 这一轮放映有没有开始过
        self._auto_paused: bool = False      # 这次暂停是"退出放映"造成的
        self._manual_paused: bool = False    # 人为暂停后禁止 PPT 在下一帧重新自动起表

        # 提醒只响一次
        self._warn_fired = False
        self._end_fired = False

        # 行为开关
        self.auto_advance: bool = False    # 翻页时是否自动切页计时（仅记录）
        self.auto_start_on_show: bool = True
        self.auto_pause_on_exit: bool = True

    # ------------------------------------------------------------ 开关
    #
    # 设置对象是唯一真源；引擎上的同名字段只是"没设置对象时"的兜底
    # （自检、单测里直接 new 一个引擎跑，不带 Settings）。

    @property
    def start_on_show(self) -> bool:
        if self.settings is not None:
            return bool(getattr(self.settings, "auto_start_on_show", True))
        return bool(self.auto_start_on_show)

    @property
    def pause_on_exit(self) -> bool:
        if self.settings is not None:
            return bool(getattr(self.settings, "auto_pause_on_exit", True))
        return bool(self.auto_pause_on_exit)

    # ------------------------------------------------------------ 基础

    @property
    def current(self) -> Speaker | None:
        if 0 <= self.index < len(self.speakers):
            return self.speakers[self.index]
        return None

    @property
    def quota(self) -> float:
        """时长优先级：讲者单独设定 > PPT 文件名匹配 > 本场统一时长。

        讲者填了分钟数就用讲者的（少数人特殊要求）；没填（0 分钟，默认）
        就去看有没有匹配的文件时长，最后落到后台设的本场时长。
        """
        sp = self.current
        if sp and sp.minutes > 0:
            return sp.quota
        if self.settings:
            matched = self.settings.match_file(self.ppt_file)
            if matched:
                return matched * 60.0
            return max(0.5, float(self.settings.default_minutes)) * 60.0
        return 0.0

    @property
    def quota_source(self) -> str:
        sp = self.current
        if sp and sp.minutes > 0:
            return "单独设定"
        if self.settings and self.settings.match_file(self.ppt_file):
            return "文件名匹配"
        return "本场时长"

    @property
    def remaining(self) -> float:
        return self.quota - self.elapsed

    @property
    def next_up(self) -> Speaker | None:
        n = self.index + 1
        return self.speakers[n] if 0 <= n < len(self.speakers) else None

    def quota_of(self, sp: Speaker | None) -> float:
        """某位讲者的有效配额：填了分钟数就用他的，没填（0）跟随本场时长。

        名单里大部分人都不单独填时长，直接填 0 靠本场时长走，
        所以算总账时必须用这个，不能直接拿 sp.quota（那样是 0）。
        """
        if sp is None:
            return 0.0
        if sp.minutes > 0:
            return sp.quota
        if self.settings:
            return max(0.5, float(self.settings.default_minutes)) * 60.0
        return 0.0

    def agenda_quotas(self) -> list[float]:
        return [self.quota_of(sp) for sp in self.speakers]

    @property
    def agenda_remaining(self) -> float:
        """全场剩余：剩余讲者配额之和 - 当前讲者已用。"""
        quotas = self.agenda_quotas()
        if 0 <= self.index < len(quotas):
            # 当前讲者按真实优先级算（可能命中文件名时长表）
            quotas[self.index] = self.quota
        if not quotas:
            # 无讲者时「全场剩余」就是当前本场时长，不能显示 -01:05 这类已用时间负值。
            return self.remaining
        total = sum(quotas[self.index:])
        used = self.elapsed if self.elapsed > 0 else 0.0
        return total - used

    # ------------------------------------------------------------ 计时

    def start(self) -> None:
        if self.running or self.quota <= 0:
            return
        self.running = True
        self._manual_paused = False
        self._last = time.monotonic()

    def pause(self, automatic: bool = False) -> None:
        if self.running:
            self.tick()
            self.running = False
            self._manual_paused = not automatic

    def toggle(self) -> None:
        if self.running:
            self.pause()
        else:
            self.start()

    def tick(self) -> float:
        """返回本次推进的秒数。由界面定时器以 ~20Hz 调用。"""
        if not self.running:
            return 0.0
        now = time.monotonic()
        dt = now - self._last
        self._last = now
        if dt < 0 or dt > 5:      # 系统休眠/卡顿保护
            dt = 0.0 if dt < 0 else min(dt, 1.0)
        self.elapsed += dt
        return dt

    def reset_current(self, hard: bool = False) -> None:
        self.elapsed = 0.0
        self.page_marks.clear()
        self._warn_fired = False
        self._end_fired = False
        self._auto_paused = False
        self._manual_paused = False
        if hard:
            self.running = False

    # ------------------------------------------------------------ 讲者切换

    def go(self, index: int, autostart: bool = False) -> None:
        if not self.speakers:
            return
        index = max(0, min(index, len(self.speakers) - 1))
        self._settle()
        self.index = index
        self.elapsed = 0.0
        self.page_marks.clear()
        self.running = False
        self._warn_fired = False
        self._end_fired = False
        self._auto_paused = False
        self._manual_paused = False
        self.speakers[index].done = False
        if autostart:
            self.start()

    def next_speaker(self, autostart: bool | None = None) -> None:
        if self.index + 1 >= len(self.speakers):
            self.finish()
            return
        if autostart is None:
            autostart = self.running or self.presenting
        self.go(self.index + 1, autostart=autostart)

    def prev_speaker(self) -> None:
        if self.index > 0:
            self.go(self.index - 1)

    def _settle(self) -> None:
        sp = self.current
        if sp:
            sp.actual = round(self.elapsed, 1)
            sp.done = True

    def finish(self) -> None:
        self._settle()
        self.pause()

    # ------------------------------------------------------------ 调时

    def adjust(self, seconds: float) -> None:
        """给当前讲者加/减时（负数为减）。

        基准必须是**当前生效配额**，不能是 sp.minutes：
        讲者填 0（跟随本场时长）时 sp.minutes 是 0，直接加减会把 20 分钟改成 1 分钟。
        """
        sp = self.current
        if not sp:
            return
        base = self.quota / 60.0
        sp.minutes = max(0.0, base + seconds / 60.0)

    # ------------------------------------------------------------ PPT 同步

    def on_ppt_state(
        self, presenting: bool, page: int, total: int, source: str, filename: str = ""
    ) -> None:
        page_changed = page != self.page
        file_changed = bool(filename) and filename != self.ppt_file
        self.presenting = presenting
        if presenting:
            self._had_presenting = True
        self.ppt_source = source if presenting else ""
        if filename:
            self.ppt_file = filename
        if total:
            self.page_total = total
        elif not presenting or file_changed:
            # 放映结束 / 稿件关了 / 换了一份稿子但总页数还没读到 —— 先清空，
            # 免得停在上一场的"共 15 页"
            self.page_total = 0
        if presenting and page:
            if page_changed and page > 0 and self.elapsed > 0:
                self.page_marks.append(round(self.elapsed, 1))
            self.page = page
        if not presenting:
            self.page = 0

    def check_alert(self) -> str | None:
        """返回 'warn' / 'end'，同一个提醒只报一次。"""
        if not self.running or not self.settings:
            return None
        rem = self.remaining
        if not self._end_fired and rem <= 0:
            self._end_fired = True
            return "end"
        warn_before = float(self.settings.warn_before)
        if not self._warn_fired and warn_before > 0 and 0 < rem <= warn_before:
            self._warn_fired = True
            return "warn"
        return None

    def maybe_autostart(self) -> bool:
        """放映刚开始时按需自动起表，返回是否触发了启动。"""
        if (self.presenting and not self.running and not self._manual_paused
                and self.start_on_show and self.quota > 0
                and self.elapsed < 0.5):
            self.start()
            return True
        return False

    def autostart_for_new_show(self) -> bool:
        """放映刚开始（上升沿）就起表。

        和 maybe_autostart 的区别：不要求 elapsed < 0.5，所以"单机版讲到一半
        切到联机"、"演讲端刚连上时 PPT 已经在放"这些情况也能接上。
        """
        if self.running or not self.start_on_show or self.quota <= 0:
            return False
        self._manual_paused = False
        self.start()
        return True

    def ppt_exit_pause(self) -> str:
        """检测到放映结束就立即暂停；仅自动暂停才会在重新放映时续跑。"""
        if self.presenting:
            if self._auto_paused:
                self._auto_paused = False
                if self.start_on_show and not self.running and self.quota > 0:
                    self.start()
                    return "resumed"
            return ""

        # 下一次新的放映可重新自动开始，只有同一次放映内的手动暂停应保持暂停。
        self._manual_paused = False
        if not self._had_presenting:
            return ""
        self._had_presenting = False
        if self.running and self.pause_on_exit:
            self.pause(automatic=True)
            self._auto_paused = True
            return "paused"
        return ""

    # ------------------------------------------------------------ 快照

    def snapshot(self) -> dict[str, Any]:
        sp = self.current
        nxt = self.next_up
        rem = self.remaining
        return {
            "running": self.running,
            "presenting": self.presenting,
            "source": self.ppt_source,
            "index": self.index,
            "count": len(self.speakers),
            "name": sp.name if sp else "",
            "title": sp.title if sp else "",
            "elapsed": round(self.elapsed, 1),
            "quota": round(self.quota, 1),
            "remaining": round(rem, 1),
            "remaining_text": countdown_text(rem),
            "elapsed_text": fmt(math.floor(self.elapsed + 1e-9)),
            "level": warn_level(rem, self.quota),
            "page": self.page,
            "page_total": self.page_total,
            "agenda_remaining": round(self.agenda_remaining, 1),
            "agenda_text": countdown_text(self.agenda_remaining),
            "next_name": nxt.name if nxt else "",
            "next_minutes": round(self.quota_of(nxt) / 60.0, 1) if nxt else 0,
            "quota_source": self.quota_source,
            "default_minutes": round(float(self.settings.default_minutes), 2) if self.settings else 0.0,
            "ppt_file": self.ppt_file,
            "count_up": bool(self.settings.count_up) if self.settings else False,
            "speakers": [
                {
                    "name": s.name,
                    "title": s.title,
                    "minutes": round(s.minutes, 2),
                    "actual": s.actual,
                    "done": s.done,
                }
                for s in self.speakers
            ],
        }

    def display_payload(self) -> dict[str, Any]:
        """演讲端要的全部数据：数字 + 该用什么颜色/字体/透明度。

        演讲端不自己算业务，拿到什么画什么，这样服务端改设置立刻全场一致。
        """
        snap = self.snapshot()
        st = self.settings
        level = snap["level"]

        if st and st.count_up:
            # 正计时：显示已用时间，超过配额才算超时
            seconds = self.elapsed
            text = fmt(seconds)
            if seconds > self.quota > 0:
                text = (st.overtime_prefix or "") + fmt(seconds - self.quota)
                level = "over"
        else:
            seconds = self.remaining
            text = countdown_text(seconds, (st.overtime_prefix or "") if st else "-")

        pal = st.palette(level) if st else {"fg": "#F2F5F9", "bg": "#0E1117"}
        return {
            "text": text,
            # 不先四舍五入：-0.96 若变成 -1.0，演讲端会比后台提前显示 -00:01。
            "seconds": seconds,
            "level": level,
            "running": snap["running"],
            "presenting": snap["presenting"],
            "count_up": bool(st.count_up) if st else False,
            "name": snap["name"],
            "title": snap["title"],
            "page": snap["page"],
            "page_total": snap["page_total"],
            "next_name": snap["next_name"],
            "quota": snap["quota"],
            "agenda_text": snap["agenda_text"],
            "fg": pal["fg"],
            "bg": pal["bg"],
            "opacity": float(st.opacity) if st else 0.88,
            "scale": float(st.scale) if st else 1.0,
            "font_family": st.font_family if st else "Bahnschrift",
            "show_page": bool(st.show_page) if st else True,
            "show_next": bool(st.show_next) if st else True,
            "show_name": bool(st.show_name) if st else True,
            "overtime_prefix": st.overtime_prefix if st else "-",
            "settings_rev": st.rev if st else 0,
        }

    def set_speakers(self, rows: list[dict], index: int | None = None) -> None:
        """整表替换（服务器端后台改讲者用）。尽量保留已计时长。"""
        old = {s.name: s for s in self.speakers}
        new: list[Speaker] = []
        for r in rows or []:
            name = str(r.get("name", "") or "").strip()
            if not name:
                continue
            prev = old.get(name)
            sp = Speaker(
                name=name,
                title=str(r.get("title", "") or ""),
                minutes=float(r.get("minutes", 0) or 0),
                actual=prev.actual if prev else 0.0,
                done=prev.done if prev else False,
            )
            new.append(sp)
        self.speakers = new
        if index is not None:
            self.index = max(0, min(int(index), max(0, len(new) - 1)))
        else:
            self.index = max(0, min(self.index, max(0, len(new) - 1)))

    # ------------------------------------------------------------ 存档

    def load(self, data: dict[str, Any]) -> None:
        speakers = data.get("speakers") or []
        self.speakers = [
            Speaker(
                name=str(s.get("name", "")),
                title=str(s.get("title", "")),
                minutes=float(s.get("minutes", 15) or 0),
                actual=float(s.get("actual", 0) or 0),
                done=bool(s.get("done", False)),
            )
            for s in speakers
        ]
        self.index = min(int(data.get("index", 0) or 0), max(0, len(self.speakers) - 1))

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "speakers": [asdict(s) for s in self.speakers],
        }

    def report(self) -> str:
        """导出对账用的文本报告。"""
        lines = ["序号\t讲者\t主题\t配额\t实际\t差额"]
        total_q = total_a = 0.0
        for i, sp in enumerate(self.speakers, 1):
            q = self.quota_of(sp)          # 0 分的讲者按本场时长算，别写 0
            a = sp.actual
            total_q += q
            total_a += a
            diff = a - q
            lines.append(
                f"{i}\t{sp.name}\t{sp.title}\t{fmt(q)}\t{fmt(a)}\t{fmt(diff, sign=True)}"
            )
        lines.append(f"-\t合计\t\t{fmt(total_q)}\t{fmt(total_a)}\t{fmt(total_a - total_q, sign=True)}")
        return "\n".join(lines)
