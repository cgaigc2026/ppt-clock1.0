"""端到端联调：起真程序，用遥控接口驱动，看状态是否按预期变。

    python tests/integration.py
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import urllib.error
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import licensing
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
# 隔离端口，避免误连/修改用户此时正在运行的 8765 后台。
with socket.socket() as _port_probe:
    _port_probe.bind(("127.0.0.1", 0))
    TEST_PORT = _port_probe.getsockname()[1]
BASE = f"http://127.0.0.1:{TEST_PORT}"

fails: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    print(f"  {'ok  ' if cond else 'FAIL'} {name} {extra if not cond else ''}")
    if not cond:
        fails.append(name)


def state() -> dict:
    with urllib.request.urlopen(BASE + "/api/state", timeout=4) as r:
        return json.loads(r.read().decode())


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=4) as r:
        return json.loads(r.read().decode())


def client_display(ident: str) -> dict:
    req = urllib.request.Request(BASE + f"/api/display?role=display&id={ident}&name=PROJ-PC",
                                 headers={"X-PPT-Client": "2"})
    with urllib.request.urlopen(req, timeout=4) as r:
        return json.loads(r.read().decode())


def post(path: str, data: dict) -> dict:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=4) as r:
        return json.loads(r.read().decode())


def cmd(name: str, extra: dict | None = None) -> None:
    post("/api/cmd", dict({"cmd": name}, **(extra or {})))


CID_A, CID_B = "a" * 32, "b" * 32


def report(data: dict, ident: str = CID_A) -> dict:
    return post("/api/report", dict(data, role="display", id=ident, name="PROJ-PC"))


def http_status(fn) -> int:
    try:
        fn()
        return 200
    except urllib.error.HTTPError as exc:
        return exc.code


def synced(ident: str) -> bool:
    s, d = state(), client_display(ident)
    return (d["text"] == s["remaining_text"] and d["quota"] == s["quota"]
            and d["running"] == s["running"] and d["agenda_text"] == s["agenda_text"])


# 预置讲者前备份原配置；测试完成后原样恢复，不碰真实会议数据。
CONFIG = ROOT / "config.json"
config_backup = CONFIG.read_bytes() if CONFIG.exists() else None
CONFIG.write_text(json.dumps({
    "port": TEST_PORT,
    "scale": 1.0,
    "speakers": [
        {"name": "张主任", "title": "专题报告", "minutes": 20},
        {"name": "李医生", "title": "病例讨论", "minutes": 10},
        {"name": "王护士长", "title": "护理要点", "minutes": 12},
    ],
    "index": 0,
    "single_timer_mode": "ppt",
}, ensure_ascii=False), encoding="utf-8")

# 设置也要从零开始，免得上次跑测试留下的「7 分钟」污染这次
SETTINGS = ROOT / "settings.json"
settings_backup = SETTINGS.read_bytes() if SETTINGS.exists() else None
SETTINGS.write_text(json.dumps({"port": TEST_PORT}), encoding="utf-8")

# 单独用临时授权文件，避免触碰真实用户的授权；使用发码私钥验证入口门禁。
private = serialization.load_pem_private_key((ROOT / "owner_private.pem").read_bytes(), password=None)
assert isinstance(private, Ed25519PrivateKey)
raw = json.dumps({"v": 1, "device": licensing.machine_id(), "expires": None},
                 separators=(",", ":"), sort_keys=True).encode()
import base64
encode = lambda x: base64.urlsafe_b64encode(x).rstrip(b"=").decode()
code = "PPT1." + encode(raw) + "." + encode(private.sign(raw))
license_dir = tempfile.TemporaryDirectory()
isolated_license = Path(license_dir.name) / "license.json"
old_env = os.environ.get("PPT_CLOCK_LICENSE_FILE")
os.environ["PPT_CLOCK_LICENSE_FILE"] = str(isolated_license)
assert licensing.activate(code)[0]
if old_env is None:
    os.environ.pop("PPT_CLOCK_LICENSE_FILE", None)
else:
    os.environ["PPT_CLOCK_LICENSE_FILE"] = old_env
env = os.environ.copy()
env["PPT_CLOCK_LICENSE_FILE"] = str(isolated_license)
proc = subprocess.Popen(
    [sys.executable, str(ROOT / "app.py")],
    cwd=str(ROOT), env=env,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
)
try:
    for _ in range(40):
        try:
            s = state()
            break
        except Exception:
            time.sleep(0.3)
    else:
        raise SystemExit("程序没起来")

    print("[1] 启动载入")
    client_display(CID_A)
    check("读到 3 位讲者", s["count"] == 3, str(s["count"]))
    check("默认第一位", s["name"] == "张主任", s["name"])
    check("剩余 20:00", s["remaining_text"] == "20:00", s["remaining_text"])
    check("未开始计时", s["running"] is False)
    check("老配置的讲者分钟数被归零（改由本场时长统管）",
          all(abs(x["minutes"]) < 1e-9 for x in s["speakers"]),
          str([x["minutes"] for x in s["speakers"]]))

    print("[2] 开始计时")
    cmd("toggle")
    time.sleep(1.6)
    s = state()
    check("运行中", s["running"] is True)
    check("时间在走", s["elapsed"] >= 1.0, f"elapsed={s['elapsed']}")
    first = s["elapsed"]

    print("[3] 加时 / 减时")
    cmd("add1")
    time.sleep(0.4)
    s = state()
    check("加 1 分配额变 21 分", abs(s["quota"] - 1260) < 1, str(s["quota"]))
    cmd("sub5")
    time.sleep(0.4)
    s = state()
    check("减 5 分配额变 16 分", abs(s["quota"] - 960) < 1, str(s["quota"]))

    print("[4] 暂停")
    cmd("pause")
    time.sleep(0.6)
    s = state()
    check("已暂停", s["running"] is False)
    frozen = s["elapsed"]
    time.sleep(1.0)
    check("暂停后不走表", abs(state()["elapsed"] - frozen) < 0.3)

    print("[5] 切讲者")
    cmd("next")
    time.sleep(0.5)
    s = state()
    check("切到李医生", s["name"] == "李医生", s["name"])
    check("清零重新计", s["elapsed"] < 0.6, str(s["elapsed"]))
    check("张主任已落账", s["speakers"][0]["done"] is True)
    check("落账值≈暂停时", abs(s["speakers"][0]["actual"] - frozen) < 1.0,
          f"{s['speakers'][0]['actual']} vs {frozen}")

    print("[6] 上一位 / 重置")
    cmd("prev")
    time.sleep(0.4)
    check("切回张主任", state()["name"] == "张主任")
    cmd("reset")
    time.sleep(0.4)
    check("重置后清零", state()["elapsed"] < 0.6)

    print("[7] 越界保护")
    for _ in range(5):
        cmd("next")
    time.sleep(0.6)
    s = state()
    check("不会跑出队列", s["index"] == 2, str(s["index"]))
    for _ in range(5):
        cmd("prev")
    time.sleep(0.6)
    check("不会跑到负号", state()["index"] == 0)

    print("[8] 服务器端改时长 → 前端跟随")
    cmd("speakers", {"speakers": [
        {"name": "张主任", "title": "", "minutes": 0},
        {"name": "李医生", "title": "", "minutes": 0},
        {"name": "王护士长", "title": "", "minutes": 0},
    ]})
    post("/api/settings", {"default_minutes": 20})
    time.sleep(0.6)
    s = state()
    check("三位讲者都按本场 20 分算", abs(s["quota"] - 1200) < 1, str(s["quota"]))
    check("全场剩余 = 3×20 分", abs(s["agenda_remaining"] - 3600) < 3,
          str(s["agenda_remaining"]))

    post("/api/settings", {"default_minutes": 25})
    time.sleep(0.6)
    s = state()
    check("改成 25 分立刻生效", s["remaining_text"] == "25:00", s["remaining_text"])
    check("不用去讲者清单一个个改", abs(s["quota"] - 1500) < 1, str(s["quota"]))
    post("/api/settings", {"default_minutes": 20})

    cmd("speakers", {"speakers": [{"name": "测试讲者", "title": "", "minutes": 0}]})
    time.sleep(0.5)
    post("/api/settings", {"default_minutes": 7, "count_up": False})
    time.sleep(0.7)
    chk = get("/api/display")
    check("缺省时长 7 分钟后端生效", abs(chk["quota"] - 420) < 1, str(chk["quota"]))
    check("前端数字跟着变", chk["text"] == "07:00", chk["text"])

    post("/api/settings", {"count_up": True, "overtime_prefix": "+"})
    time.sleep(0.7)
    chk = get("/api/display")
    check("切换正计时传到前端", chk["count_up"] is True)
    check("超时前缀传到前端", chk["overtime_prefix"] == "+", chk["overtime_prefix"])

    post("/api/settings", {"fg_warn": "#FF0000", "opacity": 0.5, "font_family": "Consolas"})
    time.sleep(0.7)
    chk = get("/api/display")
    check("配色传到前端", chk["fg"] == "#FF0000" or chk["level"] == "ok", str(chk["fg"]))
    check("透明度传到前端", abs(chk["opacity"] - 0.5) < 0.01, str(chk["opacity"]))
    check("字体传到前端", chk["font_family"] == "Consolas", chk["font_family"])

    print("[9] 设置持久化")
    st = get("/api/settings")
    check("服务端记住设置", abs(st["default_minutes"] - 7) < 0.01, str(st["default_minutes"]))
    check("版本号在涨", st.get("rev", 0) > 0, str(st.get("rev")))

    print("[10] 演讲端放映 PPT → 后台自动起表")
    post("/api/settings", {"count_up": False, "auto_start_on_show": True})
    report( {"presenting": False, "page": 0, "total": 0,
                         "source": "", "file": ""})
    time.sleep(0.5)
    cmd("reset")
    time.sleep(0.6)
    check("重置后未计时", state()["running"] is False)

    report( {"presenting": True, "page": 3, "total": 18,
                         "source": "PowerPoint", "file": "疑难病例讨论.pptx"})
    time.sleep(1.0)
    s = state()
    check("放映一开始就自动计时", s["running"] is True, str(s["running"]))
    check("后台看到放映状态", s["presenting"] is True)
    check("页码来自演讲端", s["page"] == 3, str(s["page"]))
    check("总页数来自演讲端", s["page_total"] == 18, str(s["page_total"]))
    check("来源标注了演讲端", "演讲端" in (s["source"] or ""), str(s["source"]))
    check("文件时长表能拿到文件名", s["ppt_file"].endswith(".pptx"), s["ppt_file"])

    print("[11] 后台仍可手动暂停 / 继续")
    cmd("pause")
    time.sleep(0.5)
    check("后台能暂停", state()["running"] is False)
    cmd("start")
    time.sleep(0.5)
    check("后台能继续", state()["running"] is True)
    paused_at = state()["elapsed"]
    time.sleep(1.0)
    check("继续后正常走表", state()["elapsed"] > paused_at + 0.5)

    print("[12] 关掉开关就不自动起表")
    post("/api/settings", {"auto_start_on_show": False})
    report( {"presenting": False, "page": 0, "total": 0,
                         "source": "", "file": ""})
    time.sleep(0.5)
    cmd("reset")
    time.sleep(0.6)
    report( {"presenting": True, "page": 1, "total": 18,
                         "source": "PowerPoint", "file": "疑难病例讨论.pptx"})
    time.sleep(1.0)
    check("不自动开始", state()["running"] is False, str(state()["running"]))
    post("/api/settings", {"auto_start_on_show": True})

    print("[13] 放映结束，状态归位")
    report( {"presenting": False, "page": 0, "total": 18,
                         "source": "", "file": "疑难病例讨论.pptx"})
    time.sleep(0.6)
    s = state()
    check("不再显示放映中", s["presenting"] is False)
    check("页码归零", s["page"] == 0, str(s["page"]))

    print("[13b] 没在放映也把总页数送过来")
    report( {"presenting": False, "page": 0, "total": 22,
                         "source": "", "file": "疑难病例讨论.pptx"})
    time.sleep(0.6)
    s = state()
    check("未放映仍显示总页数", s["page_total"] == 22, str(s["page_total"]))
    d = get("/api/display")
    check("显示数据带总页数", d["page_total"] == 22, str(d["page_total"]))

    print("[13c] PPT 退出全屏放映 → 自动暂停；再放映接着走")
    post("/api/settings", {"auto_pause_on_exit": True, "auto_start_on_show": True,
                           "count_up": False})
    report( {"presenting": False, "page": 0, "total": 18,
                         "source": "", "file": ""})
    time.sleep(0.4)
    cmd("reset")
    time.sleep(0.5)
    report( {"presenting": True, "page": 1, "total": 18,
                         "source": "PowerPoint", "file": "疑难病例讨论.pptx"})
    time.sleep(1.0)
    check("放映中在走表", state()["running"] is True)
    report( {"presenting": False, "page": 0, "total": 18,
                         "source": "", "file": "疑难病例讨论.pptx"})
    time.sleep(0.25)                       # 下一轮 50ms 主循环就应立即暂停
    s = state()
    if s.get("presenting") and "演讲端" not in str(s.get("source") or ""):
        print("  skip 本机 PowerPoint/WPS 正在放映，优先级高于模拟的远端退出上报")
        time.sleep(0.65)
    else:
        check("退出全屏后立即自动暂停", s["running"] is False, str(s["running"]))
        frozen_at_exit = s["elapsed"]
        time.sleep(0.65)
        check("退出后不再多走一秒", abs(state()["elapsed"] - frozen_at_exit) < 0.2,
              f"{frozen_at_exit} → {state()['elapsed']}")
    report( {"presenting": True, "page": 1, "total": 18,
                         "source": "PowerPoint", "file": "疑难病例讨论.pptx"})
    time.sleep(1.0)
    check("重新放映自动接着走", state()["running"] is True)

    print("[14] 后台能看到客户端 IP")
    client_display(CID_A)
    time.sleep(0.3)
    s = state()
    cl = s.get("clients") or []
    check("状态里带客户端清单", any(c.get("role") == "display" for c in cl), str(cl))
    check("客户端带 IP", all(c.get("ip") for c in cl), str(cl))
    check("客户端带中文身份", any(c.get("role_label") == "演讲端" for c in cl), str(cl))

    print("[14a] 单端占席、统一计时与第二端隔离")
    check("同 IP 第二演讲端显示请求返回 409", http_status(lambda: client_display(CID_B)) == 409)
    check("同 IP 第二演讲端 PPT 上报返回 409", http_status(lambda: report(
        {"presenting": True, "page": 6, "total": 99, "source": "WPS", "file": "B.pptx"}, CID_B)) == 409)
    check("伪装手机遥控也不能上报 PPT", http_status(lambda: post("/api/report", {
        "role": "remote", "id": CID_B, "presenting": True, "page": 9,
        "total": 99, "file": "B.pptx"})) == 409)
    time.sleep(0.2)
    check("拒绝端不能更改本场 PPT", state()["ppt_file"] != "B.pptx")
    cl = get("/api/clients")["clients"]
    check("客户端列表只有唯一演讲端", {r["id"] for r in cl if r["role"] == "display"} == {CID_A})
    report({"presenting": False, "page": 0, "total": 18, "source": "", "file": "A.pptx"})
    time.sleep(0.4)
    cmd("reset")
    time.sleep(0.3)
    check("本场重置同步演讲端", synced(CID_A) and not state()["running"])
    cmd("start")
    time.sleep(0.5)
    check("本场开始同步演讲端数字配额与状态", synced(CID_A) and state()["running"])
    cmd("pause")
    time.sleep(0.3)
    check("本场暂停同步演讲端", synced(CID_A) and not state()["running"])
    report({"presenting": True, "page": 2, "total": 10, "source": "WPS", "file": "A.pptx"})
    time.sleep(0.5)
    check("唯一端放映状态进入本场", state()["page"] == 2 and client_display(CID_A)["page"] == 2)
    report({"presenting": False, "page": 0, "total": 10, "source": "", "file": "A.pptx"})
    time.sleep(0.4)
    check("PPT 退出后两端共享暂停状态", synced(CID_A) and not state()["running"])
    print("[14a-2] 另一台电脑 PDF 全屏退出也能暂停")
    cmd("reset")
    report({"presenting": True, "page": 0, "total": 0, "source": "PDF", "file": ""})
    time.sleep(0.6)
    check("远端 PDF 全屏自动起表", state()["presenting"] and state()["running"])
    report({"presenting": False, "page": 0, "total": 0, "source": "", "file": ""})
    time.sleep(0.35)
    check("远端 PDF 退出全屏立即暂停", not state()["presenting"] and not state()["running"]
          and synced(CID_A))

    print("[14b] 跨机翻页指令会挂到显示数据上")
    if not state().get("presenting"):
        cmd("next_slide")
        time.sleep(0.35)
        d = get("/api/display")
        check("显示数据带上翻页指令", (d.get("ppt_cmd") or {}).get("cmd") == "next",
              str(d.get("ppt_cmd")))
        cmd("prev_slide")
        cmd("next_slide")
        time.sleep(0.25)
        commands = get("/api/display").get("ppt_cmds") or []
        check("快速连续前后翻页全部保留且有序",
              [c["cmd"] for c in commands][-3:] == ["next", "prev", "next"], str(commands))
    else:
        print("  skip 本机正在放映，指令走本机")

    print("[15] 提示音能下发给演讲端（投影那台才有音箱）")
    import tempfile
    import urllib.error
    import wave

    wav_path = Path(tempfile.gettempdir()) / "ppt_clock_warn.wav"
    with wave.open(str(wav_path), "wb") as wv:
        wv.setnchannels(1)
        wv.setsampwidth(2)
        wv.setframerate(8000)
        wv.writeframes(b"\x00\x00" * 800)
    post("/api/settings", {"warn_sound": True, "warn_sound_path": str(wav_path)})
    time.sleep(0.5)
    with urllib.request.urlopen(BASE + "/api/sound?kind=warn&id=" + CID_A, timeout=4) as r:
        blob = r.read()
        ctype = r.headers.get("Content-Type", "")
    check("能取到提示音文件", len(blob) > 44, str(len(blob)))
    check("类型是音频", "wav" in ctype or "mpeg" in ctype, ctype)
    check("同 IP 第二端不能下载提示音", http_status(lambda: get(
        "/api/sound?kind=warn&id=" + CID_B)) == 409)

    post("/api/settings", {"warn_sound": False, "warn_sound_path": ""})
    time.sleep(0.4)
    try:
        urllib.request.urlopen(BASE + "/api/sound?kind=warn&id=" + CID_A, timeout=4)
        code = 200
    except urllib.error.HTTPError as exc:
        code = exc.code
    check("没配音频就 404（演讲端退回系统提示音）", code == 404, str(code))

    print("[15b] 断线超时后接替且旧端失去席位")
    # 测试进程使用默认 12 秒 TTL；此前最后一次 A 请求来自音频下载。
    time.sleep(12.2)
    check("A 断线后 B 可接替", http_status(lambda: client_display(CID_B)) == 200)
    check("接替后旧端不能继续取显示数据", http_status(lambda: client_display(CID_A)) == 409)
    check("接替后列表只含 B", {r["id"] for r in get("/api/clients")["clients"]
          if r["role"] == "display"} == {CID_B})
    check("接替后旧端 PPT 上报被拒", http_status(lambda: report({
        "presenting": True, "page": 9, "total": 99, "file": "A.pptx"}, CID_A)) == 409)
    check("新端接替仍共享本场计时", synced(CID_B))

    print("[15c] 演讲端管理口令挑战验证")
    import hashlib
    import hmac
    from core.settings import Settings
    from core.remote_server import RemoteServer
    from control_app import ControlApp
    import secrets
    salt = secrets.token_hex(16)
    secret = hashlib.pbkdf2_hmac("sha256", b"test-admin-code", bytes.fromhex(salt), 200_000).hex()
    # 单独模拟真后台回调，测试真实接口的身份限制与一次性口令校验。
    # 集成进程由另一个进程持有设置，接口测试在本进程创建独立随机端口服务。
    class Gate:
        settings = Settings()
        _display_control_challenges = {}
        _display_control = ControlApp._display_control
    gate = Gate()
    gate.settings.display_exit_salt = salt
    gate.settings.display_exit_hash = secret
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        gate_port = probe.getsockname()[1]
    gate_server = RemoteServer(gate_port, lambda: {}, lambda _c, _p: None,
                               display_provider=lambda _id=None: {"seconds": 0},
                               display_control_provider=gate._display_control)
    assert gate_server.start()
    gate_base = f"http://127.0.0.1:{gate_server.port}"
    def gate_post(ident, action, **extra):
        req = urllib.request.Request(gate_base + "/api/display-control",
            data=json.dumps(dict(extra, id=ident, action=action)).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=4) as response:
            return json.loads(response.read())
    try:
        with urllib.request.urlopen(gate_base + "/api/display?role=display&id=" + CID_A, timeout=4):
            pass
        check("第二端不能请求管理验证", http_status(lambda: gate_post(CID_B, "challenge")) == 409)
        challenge = gate_post(CID_A, "challenge")
        check("挑战含盐和一次性随机数", bool(challenge.get("salt") and challenge.get("nonce")))
        check("错误证明不能最小化", gate_post(CID_A, "minimize", proof="bad")["ok"] is False)
        challenge = gate_post(CID_A, "challenge")
        proof = hmac.new(bytes.fromhex(secret), challenge["nonce"].encode("ascii"), hashlib.sha256).hexdigest()
        check("正确口令退出验证通过", gate_post(CID_A, "exit", proof=proof)["ok"] is True)
        check("正常退出立即从后台列表消失", not any(r["role"] == "display"
              for r in json.loads(urllib.request.urlopen(gate_base + "/api/clients", timeout=4).read())["clients"]))
        check("正常退出立即释放席位", http_status(lambda: urllib.request.urlopen(
              gate_base + "/api/display?role=display&id=" + CID_B, timeout=4)) == 200)
        check("旧端一次性证明不能重放或踢掉新端", http_status(lambda: gate_post(CID_A, "exit", proof=proof)) == 409)
        check("新端仍在席位", http_status(lambda: urllib.request.urlopen(
              gate_base + "/api/display?role=display&id=" + CID_B, timeout=4)) == 200)
    finally:
        gate_server.stop()

    print("[16] 程序仍然活着（无异常崩溃）")
    check("进程存活", proc.poll() is None)
    cmd("reset")

finally:
    proc.terminate()
    try:
        out = proc.communicate(timeout=6)[0].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        proc.kill()
        out = ""
    if out.strip():
        print("\n--- 程序输出 ---")
        print(out.strip()[:1500])
    if config_backup is None:
        CONFIG.unlink(missing_ok=True)
    else:
        CONFIG.write_bytes(config_backup)
    if settings_backup is None:
        SETTINGS.unlink(missing_ok=True)
    else:
        SETTINGS.write_bytes(settings_backup)
    license_dir.cleanup()

print()
if fails:
    print(f"失败 {len(fails)} 项: {', '.join(fails)}")
    sys.exit(1)
print("端到端全部通过")
