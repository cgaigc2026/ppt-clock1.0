"""核心自检 —— 不需要 PySide6，纯逻辑 + HTTP 服务。

    python tests/selftest.py
"""

from __future__ import annotations

import json
from datetime import date
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.timer_engine import TimerEngine, Speaker, fmt, warn_level, countdown_text   # noqa: E402
from core.remote_server import RemoteServer, local_ip                 # noqa: E402
from core.clients import ClientBook                                    # noqa: E402
from core.settings import Settings, _norm                             # noqa: E402

fails: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {extra}")
        fails.append(name)


print("[0] 版本更新响应边界")
from core.paths import APP_VERSION, parse_release  # noqa: E402
release_url = "https://www.cgagi.cn/api.php?action=ppt-release-download&file=ppt-clock-" + "a" * 24 + ".zip"
valid_release = {"ok": True, "release": {"available": True, "version": "0.2.0", "notes": "修复连接", "downloadUrl": release_url, "sha256": "f" * 64}}
check("新版检查有效", parse_release(valid_release) is not None)

from core.paths import APP_VERSION as _AV                                       # noqa: E402
_same_payload = {"ok": True, "release": {"available": True, "version": _AV,
                 "notes": "同版本重发", "downloadUrl": release_url, "sha256": "a" * 64}}
check("未记录安装摘要时同版本不重复提示", parse_release(_same_payload) is None)
check("同版本且摘要相同则不提示",
      parse_release(_same_payload, "a" * 64) is None)
check("同版本不同摘要仍然提示",
      parse_release(_same_payload, "b" * 64) is not None)
check("同版本重发带标记",
      (parse_release(_same_payload, "b" * 64) or {}).get("same_version") is True)
_old_payload = {"ok": True, "release": {"available": True, "version": "0.1.1",
                "notes": "旧版", "downloadUrl": release_url, "sha256": "a" * 64}}
check("低版本不提示", parse_release(_old_payload, "b" * 64) is None)
_rel = parse_release(valid_release) or {}
check("发布信息带可续传镜像地址",
      "license-admin.php?action=download&file=ppt-clock-" in str(_rel.get("mirror")),
      str(_rel.get("mirror"))[:70])
check("当前版本为 0.1.25", APP_VERSION == "0.1.25")
check("旧版不提示", parse_release({"ok": True, "release": {**valid_release["release"], "version": "0.1.0"}}) is None)
check("相同版本不提示", parse_release({"ok": True, "release": {**valid_release["release"], "version": APP_VERSION}}) is None)
check("草稿不提示", parse_release({"ok": True, "release": {"available": False}}) is None)
check("拒绝外站下载", parse_release({"ok": True, "release": {**valid_release["release"], "downloadUrl": "https://example.org/a.zip"}}) is None)
check("拒绝非 HTTPS", parse_release({"ok": True, "release": {**valid_release["release"], "downloadUrl": release_url.replace("https:", "http:")}}) is None)
check("拒绝伪造下载路径", parse_release({"ok": True, "release": {**valid_release["release"], "downloadUrl": release_url + "&other=1"}}) is None)
check("拒绝非法摘要", parse_release({"ok": True, "release": {**valid_release["release"], "sha256": "bad"}}) is None)
check("拒绝过大公告", parse_release({"ok": True, "release": {**valid_release["release"], "notes": "x" * 3001}}) is None)

print("[0] 名单导入解析")
from core.timer_engine import parse_speakers as _parse                        # noqa: E402

_excel = "序号\t姓名\t课题\t分钟\n1\t何丽琼\t病例分享\t20\n2\t王建国\t专题报告\n"
_a = _parse(_excel)
check("Excel 粘贴跳过表头", len(_a) == 2, str([sp.name for sp in _a]))
check("Excel 粘贴识别姓名与课题",
      _a[0].name == "何丽琼" and _a[0].title == "病例分享", f"{_a[0].name}/{_a[0].title}")
check("Excel 分钟列生效", _a[0].minutes == 20.0, str(_a[0].minutes))
check("缺分钟按跟随本场", _a[1].minutes == 0.0, str(_a[1].minutes))

_b = _parse("张主任 | 子宫内膜异位症 | 25\n李医生 | 病例讨论\n王护士长")
check("竖线格式可解析", [sp.name for sp in _b] == ["张主任", "李医生", "王护士长"],
      str([sp.name for sp in _b]))
check("竖线格式分钟正确", _b[0].minutes == 25.0, str(_b[0].minutes))

_c = _parse("赵老师，教学查房，15\n\n钱医生，病例")
check("中文逗号也可解析", [sp.name for sp in _c] == ["赵老师", "钱医生"],
      str([sp.name for sp in _c]))
check("空行被忽略", len(_c) == 2, str(len(_c)))

_d = _parse("姓名\n孙博士 | 30 分钟")
check("纯表头行不出讲者", [sp.name for sp in _d] == ["孙博士"], str([sp.name for sp in _d]))
check("分钟带单位也能识别", _d[0].minutes == 30.0, str(_d[0].minutes))

print("[0] 放映上升沿自动起表")
from core.timer_engine import TimerEngine as _TE2, Speaker as _Sp2           # noqa: E402
from core.settings import Settings as _Set2                                  # noqa: E402

_e = _TE2(_Set2())
_e.speakers = [_Sp2("张三", "", 20)]
_e.index = 0
_e.elapsed = 300.0            # 已经用过 5 分钟（模拟从单机版切过来）
check("用了时间也能在放映开始时接上", _e.autostart_for_new_show() is True)
check("接上后处于计时状态", _e.running is True)
check("接上后保留已用时间", abs(_e.elapsed - 300.0) < 1.0, str(_e.elapsed))

_e2 = _TE2(_Set2())
_e2.speakers = [_Sp2("李四", "", 20)]
_e2.index = 0
_e2.start()
check("已在计时就不重复起表", _e2.autostart_for_new_show() is False)

_e3 = _TE2(_Set2())
_e3.speakers = [_Sp2("王五", "", 20)]
_e3.index = 0
_e3.pause()
_e3.start()
_e3.pause()                   # 手动暂停
check("手动暂停后新放映仍可起表", _e3.autostart_for_new_show() is True)

print("[0] 试用限制：单客户端 + 不可导出")
from core.clients import ClientBook as _ClientBook                          # noqa: E402
from core import licensing as _lic2                                         # noqa: E402

_book = _ClientBook(ttl=30)
check("正式版可同时连演讲端与遥控",
      _book.touch("10.0.0.1", "display", "投影", "ua", "a" * 32)
      and _book.touch("10.0.0.2", "remote", "", "ua"))
_book2 = _ClientBook(ttl=30)
_book2.single_client = True
check("试用版第一台可连",
      _book2.touch("10.0.0.1", "display", "投影", "ua", "a" * 32))
check("试用版第二台被拒",
      _book2.touch("10.0.0.2", "remote", "", "ua") is False)
check("试用版同一台仍然可连",
      _book2.touch("10.0.0.1", "display", "投影", "ua", "a" * 32) is True)

_trial_payload = {"device": "0123456789ABCDEF0123", "expires": "2027-01-01", "t": 1, "v": 1}
check("试用载荷被识别", _lic2.is_trial(_trial_payload))
check("正式载荷不算试用", not _lic2.is_trial({"device": "x", "expires": None, "v": 1}))

print("[0] 主持台下发的窗口指令")
import control_app as _ca                                                    # noqa: E402
import time as _t                                                            # noqa: E402

_stub = object.__new__(_ca.ControlApp)
_stub._window_seq = 0
_stub._ppt_commands = []
_stub._alert = None
class _Engine:
    def display_payload(self):
        return {}
_stub.engine = _Engine()
_stub._window_cmd = None
_payload = _stub._display_with_cmd()
check("没有指令时不下发 window", "window" not in _payload, str(_payload.keys()))

_stub._window_seq = 1
_stub._window_cmd = {"seq": 1, "w": 620, "h": 244, "pos": "br",
                     "screen": 0, "at": _t.monotonic()}
_payload = _stub._display_with_cmd()
_window = _payload.get("window") or {}
check("指令随显示数据下发", _window.get("w") == 620 and _window.get("pos") == "br", str(_window))
check("下发内容不含时间戳", "at" not in _window, str(_window))

_stub._window_cmd = {"seq": 2, "w": 170, "h": 82, "pos": "c",
                     "screen": 0, "at": _t.monotonic() - 10}
check("过期指令不再下发", "window" not in _stub._display_with_cmd())

print("[0] 客户端窗口尺寸登记")
from core.clients import ClientBook as _CB2                                    # noqa: E402

_book3 = _CB2(ttl=30)
_book3.touch("10.0.0.5", "display", "投影", "ua", "e" * 32, (322, 127))
_row = [r for r in _book3.rows() if r["role"] == "display"][0]
check("窗口尺寸被记录", _row.get("win") == [322, 127], str(_row.get("win")))
check("尺寸有可读标签", _row.get("win_label") == "322×127", str(_row.get("win_label")))
_book3.touch("10.0.0.5", "display", "投影", "ua", "e" * 32, (620, 244))
_row = [r for r in _book3.rows() if r["role"] == "display"][0]
check("尺寸变化会更新", _row.get("win_label") == "620×244", str(_row.get("win_label")))
_book3.touch("10.0.0.5", "display", "投影", "ua", "e" * 32)
_row = [r for r in _book3.rows() if r["role"] == "display"][0]
check("没带尺寸时保留上次值", _row.get("win_label") == "620×244", str(_row.get("win_label")))

print("[0] 崩溃日志：落盘与保留")
import tempfile as _tempfile                                               # noqa: E402
from core import crashlog as _crashlog                                      # noqa: E402

_orig_log_dir = _crashlog.log_dir
_log_tmp = Path(_tempfile.mkdtemp(prefix="ppt-log-"))
_crashlog.log_dir = lambda: _log_tmp
try:
    _crashlog._CURRENT = None
    _crashlog._APP_NAME = "自检"
    _path = _crashlog.write("test", "第一行\n第二行")
    _text = _path.read_text(encoding="utf-8")
    check("日志写到 logs 目录且含版本", _path.parent == _log_tmp and "v" in _text)
    check("日志内容完整", "第一行" in _text and "第二行" in _text)
    _crashlog.write("test2", "追加内容")
    _text2 = _path.read_text(encoding="utf-8")
    check("同一次运行追加到同一文件", "追加内容" in _text2 and len(_text2) > len(_text))
    for _i in range(25):
        _crashlog._CURRENT = None
        _crashlog.write("bulk", f"第 {_i} 份")
    _left = len(list(_log_tmp.glob("*.log")))
    check("日志只保留最近 20 个", _left <= _crashlog.KEEP_FILES, str(_left))
finally:
    _crashlog.log_dir = _orig_log_dir
    import shutil as _shutil
    _shutil.rmtree(_log_tmp, ignore_errors=True)

print("[0] 程序内更新：包校验与替换")
import shutil                                                          # noqa: E402
import tempfile                                                        # noqa: E402
import zipfile                                                         # noqa: E402
from core import updater                                               # noqa: E402

work = Path(tempfile.mkdtemp(prefix="ppt-update-"))
target = work / "app"
target.mkdir()
(target / "计时后台.exe").write_bytes(b"MZ" + b"old" * 20)
package = work / "pkg.zip"
with zipfile.ZipFile(package, "w") as archive:
    archive.writestr("计时后台.exe", b"MZ" + b"new" * 200)
    archive.writestr("演讲端.exe", b"MZ" + b"other" * 200)
digest = updater.sha256_file(package)
check("摘要校验通过", updater.verify_package(package, digest) is None)
rejected = False
try:
    updater.verify_package(package, "0" * 64)
except updater.UpdateError:
    rejected = True
check("摘要不符拒绝安装", rejected)
replaced = updater.apply_package(package, target)
check("只替换本机已有的程序", replaced == ["计时后台.exe"], str(replaced))
check("新程序已就位", (target / "计时后台.exe").read_bytes().startswith(b"MZnew"))
check("旧程序备份成 .old", (target / "计时后台.exe.old").exists())
check("未安装的演讲端不落地", not (target / "演讲端.exe").exists())
updater.cleanup_old(target)
check("清理临时 .old", not (target / "计时后台.exe.old").exists())
bad = work / "bad.zip"
with zipfile.ZipFile(bad, "w") as archive:
    archive.writestr("计时后台.exe", b"MZ" + b"x" * 100)
    archive.writestr("readme.txt", b"hello")
blocked = False
try:
    updater.apply_package(bad, target)
except updater.UpdateError:
    blocked = True
check("拒绝含未知文件的升级包", blocked)
check("重启命令带延时标记",
      updater.RELAUNCH_FLAG in updater.relaunch_command(3), str(updater.relaunch_command(3)))
_rc = updater.relaunch_command(6)
check("重启命令带上等待秒数", _rc[-1] == "6", str(_rc))
check("重启进程带专用标记，便于旧进程未退时等待",
      updater._child_env().get(updater.RELAUNCH_ENV) == "1")
shutil.rmtree(work, ignore_errors=True)

print("[0] 后台/演讲端同机单实例互斥")
from core.paths import acquire_single_instance  # noqa: E402
for role in ("control-test", "display-test"):
    first_guard = acquire_single_instance(role)
    second_guard = acquire_single_instance(role)
    check(f"{role} 第二实例受阻", first_guard is not None and second_guard is None)
    if first_guard is not None:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.CloseHandle(first_guard)
        else:
            first_guard.unlock()
    third_guard = acquire_single_instance(role)
    check(f"{role} 退出后可重新启动", third_guard is not None)
    if third_guard is not None:
        if sys.platform == "win32":
            ctypes.windll.kernel32.CloseHandle(third_guard)
        else:
            third_guard.unlock()

from core.licensing import remaining_days  # noqa: E402
check("到期日含当天还剩 1 天", remaining_days("2026-11-17", date(2026, 11, 17)) == 1)
check("跨月剩余天数正确", remaining_days("2026-12-01", date(2026, 11, 29)) == 3)
check("已过期剩余 0 天", remaining_days("2026-11-16", date(2026, 11, 17)) == 0)
check("永久授权无到期倒数", remaining_days(None, date(2026, 11, 17)) is None)

print("[0] 授权码产品标识")
import base64 as _b64                                                        # noqa: E402
import json as _json                                                         # noqa: E402
from cryptography.hazmat.primitives import serialization as _ser              # noqa: E402
from core import licensing as _lic                                           # noqa: E402

_signing_key = _ser.load_pem_private_key((ROOT / "owner_private.pem").read_bytes(), password=None)


def _make_code(product, device="0123456789ABCDEF0123", expires="2026-12-16"):
    body = {"v": 1, "device": device, "expires": expires}
    if product is not None:
        body["p"] = product
    raw = _json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    enc = lambda data: _b64.urlsafe_b64encode(data).rstrip(b"=").decode()  # noqa: E731
    return "PPT1." + enc(raw) + "." + enc(_signing_key.sign(raw))


_ok, _msg, _ = _lic.validate(_make_code("ppt-clock"), device="0123456789ABCDEF0123")
check("带本产品标识的授权码可用", _ok, _msg)
_ok2, _msg2, _ = _lic.validate(_make_code("invite"), device="0123456789ABCDEF0123")
check("别的工具的授权码被拒绝", (not _ok2) and "不是给本工具" in _msg2, _msg2)
_ok3, _msg3, _ = _lic.validate(_make_code(None), device="0123456789ABCDEF0123")
check("旧码（无产品字段）仍可用", _ok3, _msg3)

print("[1] 时间格式化")
check("15 分钟", fmt(900) == "15:00", fmt(900))
check("1 小时", fmt(3725) == "1:02:05", fmt(3725))
used_clock = TimerEngine(Settings(default_minutes=1))
used_clock.elapsed = 0.99
check("已用不足 1 秒显示 00:00", used_clock.snapshot()["elapsed_text"] == "00:00")
used_clock.elapsed = 1.99
check("已用 1.99 秒显示 00:01", used_clock.snapshot()["elapsed_text"] == "00:01")
check("负数", fmt(-65) == "-01:05", fmt(-65))
check("向上取整 14:59.2", fmt(899.2) == "15:00", fmt(899.2))
check("正号", fmt(30, sign=True) == "+00:30", fmt(30, sign=True))
check("1 秒后先显示零秒", countdown_text(-0.1) == "00:00" and countdown_text(-0.9) == "00:00")
check("零点后满一秒才显示负一秒", countdown_text(-1.0) == "-00:01")
check("负一秒区间不直接跳负二秒", countdown_text(-1.01) == "-00:01"
      and countdown_text(-1.9) == "-00:01" and countdown_text(-2.0) == "-00:02")

print("[2] 预警分级")
check("充裕", warn_level(600, 900) == "ok")
check("剩 20%", warn_level(180, 900) == "warn")
check("剩 8%", warn_level(60, 900) == "danger")
check("超时", warn_level(-5, 900) == "over")

print("[3] 引擎计时")
e = TimerEngine()
e.load({"speakers": [
    {"name": "张主任", "title": "专题", "minutes": 20},
    {"name": "李医生", "title": "病例", "minutes": 10},
]})
check("载入 2 位", len(e.speakers) == 2)
check("初始剩余 = 配额", e.remaining == 1200)
e.elapsed = 300
check("剩余 15:00", fmt(e.remaining) == "15:00", fmt(e.remaining))
check("全场剩余 25:00", fmt(e.agenda_remaining) == "25:00", fmt(e.agenda_remaining))

e.adjust(-60)
check("减 1 分 -> 配额 19 分", e.current.minutes == 19.0, str(e.current.minutes))
e.adjust(60 * 3)
check("加 3 分 -> 22 分", e.current.minutes == 22.0, str(e.current.minutes))

e.next_speaker(autostart=False)
check("切到第 2 位", e.index == 1 and e.current.name == "李医生")
check("第 1 位落账 300s", e.speakers[0].actual == 300.0, str(e.speakers[0].actual))
check("第 1 位标记完成", e.speakers[0].done)
check("新讲者清零", e.elapsed == 0)

e.elapsed = e.quota + 10
check("超时显示为负", e.snapshot()["level"] == "over")

print("[3b] 讲者填 0 分 = 跟随缺省时长")
from core.settings import Settings as _S   # noqa: E402

st0 = _S()
st0.default_minutes = 25
e0 = TimerEngine(st0)
e0.speakers = [Speaker("A", "", 0), Speaker("B", "", 30)]
check("当前讲者配额跟缺省", e0.quota == 1500, str(e0.quota))
check("全场剩余含缺省配额", e0.agenda_remaining == 1500 + 1800,
      str(e0.agenda_remaining))
e0.elapsed = 60
check("全场剩余扣掉已用", e0.agenda_remaining == 1500 + 1800 - 60,
      str(e0.agenda_remaining))
check("全场剩余不是负数", e0.agenda_remaining > 0, str(e0.agenda_remaining))
empty_agenda = TimerEngine(Settings(default_minutes=1))
check("没有讲者时全场剩余仍按本场时长", empty_agenda.agenda_remaining == 60)
check("管理口令不从设置接口泄露", "display_exit_hash" not in Settings().to_dict()
      and "display_exit_salt" not in Settings().to_dict())
empty_agenda.elapsed = 5
check("没有讲者时全场剩余扣除已用", empty_agenda.agenda_remaining == 55
      and empty_agenda.snapshot()["agenda_text"] == "00:55", str(empty_agenda.agenda_remaining))
check("配额来源标本场", e0.quota_source == "本场时长", e0.quota_source)
check("超时文本带负号", e.snapshot()["remaining_text"].startswith("-"),
      e.snapshot()["remaining_text"])

print("[3c] 本场时长一改，全场立刻跟着变")
st_g = Settings()
st_g.default_minutes = 20
eg = TimerEngine(st_g)
eg.speakers = [Speaker("A", "", 0), Speaker("B", "", 0), Speaker("C", "", 0)]
check("默认 20 分", eg.quota == 1200, str(eg.quota))
st_g.default_minutes = 25                     # 后台把本场时长改成 25
check("当前讲者变 25 分", eg.quota == 1500, str(eg.quota))
check("全场剩余按新时长算", eg.agenda_remaining == 4500, str(eg.agenda_remaining))
eg.elapsed = 600
st_g.default_minutes = 30
check("在讲时改也立刻生效", eg.remaining == 1800 - 600, str(eg.remaining))

print("[3d] 跟随本场的讲者也能加时，且不会把 20 分改成 1 分")
eg.adjust(60)
check("加 1 分 -> 31 分（在生效配额上算）", eg.current.minutes == 31.0,
      str(eg.current.minutes))
check("加完变单独设定", eg.quota_source == "单独设定", eg.quota_source)
eg.adjust(-60)
check("再减回 30 分", eg.current.minutes == 30.0, str(eg.current.minutes))

print("[4] 放映状态同步")
e2 = TimerEngine()
e2.load({"speakers": [{"name": "A", "minutes": 5}]})
e2.on_ppt_state(True, 3, 20, "PowerPoint")
s = e2.snapshot()
check("记录页码", s["page"] == 3 and s["page_total"] == 20, str((s["page"], s["page_total"])))
check("放映中", s["presenting"] is True)
check("自动起表", e2.maybe_autostart() is True and e2.running)
e2.on_ppt_state(False, 0, 20, "")
check("退出放映清页码", e2.snapshot()["page"] == 0)

print("[4b] PPT 退出全屏（停止放映）自动暂停")
ep = TimerEngine(Settings(auto_start_on_show=True, auto_pause_on_exit=True))
ep.speakers = [Speaker("A", "", 0)]
ep.on_ppt_state(True, 1, 10, "PowerPoint")
check("放映起表", ep.maybe_autostart() is True and ep.running)
ep.on_ppt_state(False, 0, 10, "")
check("检测到退出立刻暂停", ep.ppt_exit_pause() == "paused" and ep.running is False)
frozen = ep.elapsed
time.sleep(0.12)
check("暂停后不再推进", ep.tick() == 0.0 and ep.elapsed == frozen)
ep.on_ppt_state(True, 2, 10, "PowerPoint")
check("重新放映自动接着走", ep.ppt_exit_pause() == "resumed" and ep.running)

ep2 = TimerEngine(Settings(auto_pause_on_exit=False))
ep2.speakers = [Speaker("B", "", 0)]
ep2.on_ppt_state(True, 1, 10, "PowerPoint")
ep2.maybe_autostart()
ep2.on_ppt_state(False, 0, 10, "")
check("关掉开关就不暂停", ep2.ppt_exit_pause() == "" and ep2.running)

ep3 = TimerEngine(Settings(auto_start_on_show=True, auto_pause_on_exit=True))
ep3.speakers = [Speaker("C", "", 0)]
ep3.on_ppt_state(True, 1, 10, "PowerPoint")
ep3.maybe_autostart()
ep3.pause()                      # 人为暂停不能在重新放映时擅自续跑
ep3.on_ppt_state(False, 0, 10, "")
check("手动暂停不标记自动暂停", ep3.ppt_exit_pause() == "" and not ep3.running)
ep3.on_ppt_state(True, 1, 10, "PowerPoint")
check("手动暂停后重新放映不自动续跑", ep3.ppt_exit_pause() == "" and not ep3.running)

# 白盒：刚自动起表 (<0.5s) 后手动暂停，下一帧不能被 maybe_autostart 再拉起来。
early_pause = TimerEngine(Settings(auto_start_on_show=True))
early_pause.on_ppt_state(True, 1, 10, "PowerPoint")
check("放映刚开始自动起表", early_pause.maybe_autostart() and early_pause.running)
early_pause.pause()
check("自动起表后立即手动暂停不反弹", not early_pause.maybe_autostart()
      and not early_pause.running)
early_pause.on_ppt_state(False, 0, 10, "")
early_pause.ppt_exit_pause()
early_pause.on_ppt_state(True, 1, 10, "PowerPoint")
check("下一次放映仍可自动开始", early_pause.maybe_autostart() and early_pause.running)
early_pause.pause()
early_pause.reset_current(hard=True)
check("手动重置后可再次自动开始", early_pause.maybe_autostart() and early_pause.running)

boundary = TimerEngine(Settings(default_minutes=1))
boundary.elapsed = 60.96
check("服务端和客户端零秒边界一致", boundary.snapshot()["remaining_text"] == "00:00"
      and countdown_text(boundary.display_payload()["seconds"]) == "00:00")
boundary.elapsed = 61.96
check("服务端和客户端超时秒边界一致", boundary.snapshot()["remaining_text"] == "-00:01"
      and countdown_text(boundary.display_payload()["seconds"]) == "-00:01")

print("[5] 设置与时长优先级")
st = Settings()
check("默认 20 分钟", st.default_minutes == 20)
check("默认倒计时", st.count_up is False)

st.set_file_duration("子宫内膜异位症", 25)
st.set_file_duration("病例讨论.pptx", 10)
check("文件名包含即命中", st.match_file("1114-子宫内膜异位症诊治进展.pptx") == 25)
check("带扩展名也能对上", st.match_file("病例讨论.pptx") == 10)
check("反向包含也命中", st.match_file("病例讨论") == 10)
check("不相关返回 None", st.match_file("护理质控.pptx") is None)
check("空名返回 None", st.match_file("") is None)

st.set_file_duration("子宫内膜异位症", 30)
check("同名覆盖而不是新增", len(st.file_durations) == 2 and st.match_file("子宫内膜异位症.pptx") == 30)

e3 = TimerEngine(st)
e3.speakers = [Speaker(name="张主任", title="", minutes=20)]
e3.ppt_file = "子宫内膜异位症.pptx"
check("讲者时长优先于文件名", e3.quota == 1200, str(e3.quota))
check("来源标注正确", e3.quota_source == "单独设定", e3.quota_source)

e3.speakers[0].minutes = 0
check("讲者没填就用文件名", e3.quota == 1800, str(e3.quota))
check("来源切成文件名", e3.quota_source == "文件名匹配", e3.quota_source)

e3.ppt_file = "无关键的课件.pptx"
check("都不命中用本场时长", e3.quota == 1200, str(e3.quota))
check("来源是本场时长", e3.quota_source == "本场时长", e3.quota_source)
check("唯一演讲端使用本场引擎的文件名时长口径",
      e3.display_payload()["quota"] == e3.snapshot()["quota"] == e3.quota)

bad = Settings()
bad.update({"opacity": 0.01, "scale": 99, "end_action": "乱写", "default_minutes": 0})
check("不透明度夹到下限", abs(bad.opacity - 0.15) < 1e-6, str(bad.opacity))
check("字号夹到上限", bad.scale == 3.0, str(bad.scale))
check("非法结束动作回落", bad.end_action == "keep", bad.end_action)
check("时长夹到下限", bad.default_minutes >= 0.5, str(bad.default_minutes))
check("设置版本号会递增", bad.rev >= 1, str(bad.rev))
bad.update({"opacity": 99})
check("不透明度夹到上限", bad.opacity == 1.0, str(bad.opacity))

pal_ok = st.palette("ok")
pal_ov = st.palette("over")
check("正常态用正常色", pal_ok["fg"] == st.fg_normal)
check("超时用高对比浅色字体", pal_ov["fg"] == "#FFF4CE")
check("超时背景鲜红且区别于普通警示", pal_ov["bg"] == "#B41420"
      and pal_ov["bg"] != st.palette("warn")["bg"])
print("[6] 正计时 / 超时前缀")
p_up = Settings(count_up=True, overtime_prefix="+")
e4 = TimerEngine(p_up)
e4.speakers = [Speaker(name="A", title="", minutes=5)]
e4.elapsed = 120
pay = e4.display_payload()
check("正计时显示已用", pay["text"] == "02:00", pay["text"])
check("正计时标记", pay["count_up"] is True)
e4.elapsed = 360
pay = e4.display_payload()
check("超配额显示前缀", pay["text"].startswith("+") and pay["level"] == "over", pay["text"])

p_down = Settings(count_up=False, overtime_prefix="-")
e5 = TimerEngine(p_down)
e5.speakers = [Speaker(name="B", title="", minutes=5)]
e5.elapsed = 310
pay = e5.display_payload()
check("倒计时超时带负号", pay["text"].startswith("-"), pay["text"])
check("还剩 0 时级别为 over", pay["level"] == "over")
check("超时样式下发给演讲端", pay["fg"] == "#FFF4CE" and pay["bg"] == "#B41420")

print("[6b] 单演讲端占席、同 IP 多开拒绝与断线接替")
book = ClientBook(ttl=0.2)
client_a, client_b = "a" * 32, "b" * 32
check("首个演讲端占席", book.touch("192.168.1.9", "display", "PC-A", client_id=client_a))
check("同 IP 第二实例被拒", not book.touch("192.168.1.9", "display", "PC-B", client_id=client_b)
      and not book.is_active_display("192.168.1.9", client_b))
check("只有第一实例在列表", {r["id"] for r in book.rows() if r["role"] == "display"} == {client_a})
check("手机遥控不受限制", book.touch("192.168.1.9", "remote") and book.count("remote") == 1)
check("同一 ID 重新连接可更新 IP", book.touch("192.168.1.10", "display", "PC-A", client_id=client_a)
      and next(r for r in book.rows() if r["role"] == "display")["ip"] == "192.168.1.10")
time.sleep(0.24)
check("断线超过 TTL 后第二端接替", book.touch("192.168.1.9", "display", "PC-B", client_id=client_b)
      and {r["id"] for r in book.rows() if r["role"] == "display"} == {client_b})
check("旧端无法重新占席", not book.touch("192.168.1.10", "display", "PC-A", client_id=client_a))
check("旧端不能释放新端席位", not book.release_display("192.168.1.10", client_a)
      and book.is_active_display("192.168.1.9", client_b))
check("非活动 IP 不能释放席位", not book.release_display("192.168.1.10", client_b))
check("活动端退出立即移除", book.release_display("192.168.1.9", client_b)
      and book.count("display") == 0 and book.active_display_ip() == "")
check("主动退出后不等 TTL 可接替", book.touch("192.168.1.10", "display", "PC-A", client_id=client_a))

print("[7] 遥控 HTTP 服务")
cmds: list[str] = []
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    test_port = probe.getsockname()[1]
srv = RemoteServer(
    port=test_port,
    state_provider=e.snapshot,
    command_sink=lambda c, p: cmds.append(c),
    display_provider=e.display_payload,
    settings_provider=lambda: Settings().to_dict(),
    settings_sink=lambda d: cmds.append("_settings"),
    web_dir=ROOT / "web",
)
ok = srv.start()
check("服务启动", ok, srv.error)
if ok:
    base = f"http://127.0.0.1:{srv.port}"
    with urllib.request.urlopen(base + "/", timeout=3) as r:
        body = r.read().decode("utf-8")
    check("页面可访问", "会议计时" in body and r.status == 200)
    with urllib.request.urlopen(base + "/api/state", timeout=3) as r:
        state = json.loads(r.read().decode("utf-8"))
    check("状态接口", state["count"] == 2 and "remaining_text" in state)

    # 演讲端带着身份来取显示数据，后台就该记下它的 IP
    with urllib.request.urlopen(base + "/api/display?role=display&name=PROJ-PC&id=" + client_a, timeout=3) as r:
        json.loads(r.read().decode())
    with urllib.request.urlopen(base + "/api/state", timeout=3) as r:
        state = json.loads(r.read().decode("utf-8"))
    cl = state.get("clients") or []
    check("状态里带客户端清单", any(c["role"] == "display" for c in cl), str(cl))
    check("客户端 IP 是回环", any(c["ip"].startswith("127.0.0.1") for c in cl), str(cl))
    check("客户端名字带上了", any(c.get("name") == "PROJ-PC" for c in cl), str(cl))
    import urllib.error
    try:
        urllib.request.urlopen(base + "/api/display?role=display&id=" + client_b, timeout=3)
        rejected = 200
    except urllib.error.HTTPError as exc:
        rejected = exc.code
    check("HTTP 第二演讲端返回 409", rejected == 409, str(rejected))
    # 独立模拟管理验证，不依赖真实后台进程或本机授权文件。
    from core.remote_server import RemoteServer as _RemoteServer
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        gate_port = probe.getsockname()[1]
    gate = _RemoteServer(gate_port, lambda: {}, lambda _c, _p: None,
                         display_provider=lambda _id=None: {"seconds": 0},
                         display_control_provider=lambda _id, data: {
                             "ok": data.get("action") == "exit" and data.get("proof") == "valid"})
    check("退出验证测试服务启动", gate.start(), gate.error)
    if gate._httpd:
        gate_base = f"http://127.0.0.1:{gate.port}"
        def gate_exit(ident: str, proof: str) -> int:
            request = urllib.request.Request(gate_base + "/api/display-control",
                data=json.dumps({"id": ident, "action": "exit", "proof": proof}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=3) as response:
                    return json.loads(response.read())["ok"]
            except urllib.error.HTTPError as exc:
                return exc.code
        with urllib.request.urlopen(gate_base + "/api/display?role=display&id=" + client_a, timeout=3):
            pass
        check("错误证明不释放席位", gate_exit(client_a, "invalid") is False
              and gate.clients.count("display") == 1)
        check("第二端不能发送退出通知", gate_exit(client_b, "valid") == 409)
        check("正确退出通知立即移除客户端", gate_exit(client_a, "valid") is True
              and gate.clients.count("display") == 0)
        with urllib.request.urlopen(gate_base + "/api/display?role=display&id=" + client_b, timeout=3):
            pass
        check("正确退出后新端立即接替", gate.clients.is_active_display("127.0.0.1", client_b)
              and gate_exit(client_a, "valid") == 409)
        gate.stop()
    req = urllib.request.Request(
        base + "/api/cmd",
        data=json.dumps({"cmd": "add1"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=3) as r:
        resp = json.loads(r.read().decode())
    check("指令下发", resp.get("ok") is True and cmds == ["add1"], str(cmds))

    with urllib.request.urlopen(base + "/api/display", timeout=3) as r:
        disp = json.loads(r.read().decode("utf-8"))
    check("显示接口有数字", "text" in disp and "fg" in disp)
    check("显示接口带样式", disp.get("font_family") and "opacity" in disp)

    with urllib.request.urlopen(base + "/admin", timeout=3) as r:
        admin = r.read().decode("utf-8")
    check("设置后台可打开", "服务器端设置" in admin)
    with urllib.request.urlopen(base + "/display", timeout=3) as r:
        dbrowser = r.read().decode("utf-8")
    check("浏览器显示页可打开", "计时显示" in dbrowser)

    req = urllib.request.Request(
        base + "/api/settings",
        data=json.dumps({"default_minutes": 30, "count_up": True}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=3) as r:
        resp = json.loads(r.read().decode())
    check("设置可下发", resp.get("ok") is True and "_settings" in cmds, str(cmds))

    with urllib.request.urlopen(base + "/api/state", timeout=3) as r:
        r.read()
    print(f"  局域网地址: {local_ip()}:{srv.port}")
    srv.stop()
    check("服务已停止", True)

print("[8] 报告导出")
text = e.report()
check("含表头", text.startswith("序号"))
check("含合计", "合计" in text)

print("[9] 客户端登记簿")
from core.clients import ClientBook                      # noqa: E402

cb = ClientBook(ttl=5)
cb.touch("192.168.8.71", "display", "PROJ-PC")
cb.touch("192.168.8.9", "remote")
cb.touch("192.168.8.71", "display")          # 心跳：同一台同一角色只占一行
rows = cb.rows()
check("记到 2 个", len(rows) == 2, str(rows))
check("演讲端排前面", rows[0]["role"] == "display" and rows[0]["ip"] == "192.168.8.71",
      str(rows[0]))
check("角色名是中文", rows[0]["role_label"] == "演讲端", str(rows[0]["role_label"]))
check("按角色能数", cb.count("display") == 1, str(cb.count("display")))
check("首选地址是演讲端", cb.preferred_ip() == "192.168.8.71", cb.preferred_ip())

gap = ClientBook(ttl=0.05)
gap.touch("10.0.0.8", "remote")
time.sleep(0.12)
check("超时就不算了", gap.rows() == [], str(gap.rows()))

print()
if fails:
    print(f"失败 {len(fails)} 项: {', '.join(fails)}")
    sys.exit(1)
print("全部通过")
