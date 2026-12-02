"""演讲端窗口的界面行为测试（需要 QApplication，用离屏渲染）。

    python tests/ui_test.py

覆盖：
  * 拖大窗口 → 字号跟着变大
  * 恢复上次的位置/尺寸
  * 窗口太小 → 自动收起名字和底部，只留数字
  * 手动调过尺寸后，服务端改字号不再抢
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtNetwork import QNetworkAccessManager
from PySide6.QtWidgets import QApplication, QLineEdit

from core.settings import Settings
from core.timer_engine import TimerEngine, Speaker
from ui.display_window import DisplayWindow, MIN_W, MIN_H

fails: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    print(f"  {'ok  ' if cond else 'FAIL'} {name} {extra if not cond else ''}")
    if not cond:
        fails.append(name)


def main() -> int:
    app = QApplication(sys.argv)

    settings = Settings()
    engine = TimerEngine(settings)
    engine.speakers = [
        Speaker("李医生", "疑难病例讨论", 10),
        Speaker("王护士长", "围手术期护理要点", 12),
    ]
    engine.elapsed = 188
    engine.page, engine.page_total = 5, 28
    payload = engine.display_payload()

    win = DisplayWindow(fullscreen=False)
    win.show()
    win.apply(payload)
    app.processEvents()

    print("[1] 默认尺寸")
    check("默认紧凑 170×82", (win.width(), win.height()) == (170, 82),
          f"{win.width()}×{win.height()}")
    base_pt = win.lbl_time.font().pointSize()
    check("紧凑窗口字号醒目", base_pt >= 36, str(base_pt))
    check("演讲端不占任务栏", bool(win.windowFlags() & Qt.Tool))
    check("没有白色进度条", not hasattr(win, "bar"))
    # 默认 170×82 属于“极小”档，按设计只显示数字；放大到常规尺寸才显示名字与底部
    check("极小档只显示数字", not win.lbl_name.isVisible() and not win.lbl_sub.isVisible())
    win.resize(322, 127)
    win.apply(payload)
    app.processEvents()
    check("放大后名字可见", win.lbl_name.isVisible())
    check("放大后底部可见", win.lbl_sub.isVisible())
    win.resize(170, 82)
    win.apply(payload)
    app.processEvents()
    check("缩回极小档只剩数字", not win.lbl_name.isVisible())
    win.show_connecting()
    check("后台离线显示正在连接", win.lbl_time.text() == "正在连接....",
          win.lbl_time.text())
    check("断线后不残留讲者和页码", not win.lbl_name.text() and not win.lbl_sub.text())
    hidden: list[int] = []
    win.minimizeRequested.connect(lambda: hidden.append(1))
    win.minimizeRequested.emit()
    check("演讲端可请求隐藏到托盘", hidden == [1])
    win.apply(payload)
    check("连接成功恢复倒计时", win.lbl_time.text() == payload["text"],
          win.lbl_time.text())

    print("[1b] 倒计时末 10 秒呼吸和负数醒目显示")
    near = dict(payload, seconds=10.0, running=True)
    win.apply(near)
    from PySide6.QtCore import QAbstractAnimation
    check("运行到 10 秒开始呼吸", win._breathing and win._breath.state() == QAbstractAnimation.Running)
    win.set_seconds(9.5)
    check("10 秒内呼吸持续", win._breathing)
    win.set_seconds(0.0)
    check("零秒恢复常亮", not win._breathing and win._time_effect.opacity() == 1.0)
    win.set_seconds(-0.1)
    check("越过零点仍显示 00:00", win.lbl_time.text() == "00:00" and not win._overtime)
    win.set_seconds(-1.0)
    check("满一秒才显示负数并切醒目背景", win.lbl_time.text() == "-00:01" and win._overtime
          and win._background_color().name().upper() == "#B41420"
          and win._background_color().alpha() == 255, str(win._overtime))
    check("负数数字对比色", "#FFF4CE" in win.lbl_time.styleSheet(),
          win.lbl_time.styleSheet())
    win.set_seconds(11.0)
    check("回到 11 秒关闭呼吸和超时态", not win._breathing and not win._overtime)
    win.apply(dict(payload, seconds=5.0, running=False))
    check("暂停时不呼吸", not win._breathing)
    win.apply(dict(payload, seconds=5.0, running=True, count_up=True))
    check("正计时 5 秒不呼吸", not win._breathing)
    win.apply(dict(payload, seconds=10.0, running=True))
    win.show_connecting()
    check("断线时呼吸立即停止", not win._breathing and win._time_effect.opacity() == 1.0)
    win.apply(payload)

    print("[2] 拖大 → 字号变大")
    win.resize(620, 300)
    app.processEvents()
    big = win.lbl_time.font().pointSize()
    check("字号变大", big > base_pt, f"{base_pt} → {big}")
    check("名字字号同步变大", win.lbl_name.font().pointSize() > 11,
          str(win.lbl_name.font().pointSize()))
    check("变大后仍没有进度条", not hasattr(win, "bar"))

    print("[3] 拖小 → 字号变小")
    win.resize(260, 128)
    app.processEvents()
    check("字号变小", win.lbl_time.font().pointSize() < big,
          str(win.lbl_time.font().pointSize()))
    check("文字不会溢出窗口",
          win.lbl_time.sizeHint().width() <= win.width(),
          f"hint={win.lbl_time.sizeHint().width()} w={win.width()}")

    print("[4] 超小窗口只留数字")
    win.resize(MIN_W, MIN_H)
    app.processEvents()
    check("进入精简模式", win._tiny is True)
    check("名字自动隐藏", win.lbl_name.isVisible() is False)
    check("底部自动隐藏", win.lbl_sub.isVisible() is False)
    win.resize(400, 196)
    app.processEvents()
    check("放大后名字回来", win.lbl_name.isVisible() is True)

    print("[5] 恢复上次位置和尺寸")
    win.apply_geometry([120, 90, 620, 300])
    app.processEvents()
    check("位置恢复", (win.x(), win.y()) == (120, 90), f"{win.x()},{win.y()}")
    check("尺寸恢复", (win.width(), win.height()) == (620, 300),
          f"{win.width()}×{win.height()}")
    win.apply_geometry(None)
    check("空数据不报错", True)
    win.apply_geometry([1, 2, 5, 5])          # 过小要夹到下限
    app.processEvents()
    check("过小尺寸被夹到下限",
          win.width() >= MIN_W and win.height() >= MIN_H,
          f"{win.width()}×{win.height()}")

    print("[6] sizeChanged 信号（外层靠它存盘）")
    hits: list[int] = []
    win.sizeChanged.connect(lambda: hits.append(1))
    win.resize(500, 240)
    app.processEvents()
    check("resize 会通知外层", len(hits) > 0, str(len(hits)))

    print("[7] 手动调过尺寸后，服务端不再抢")
    win.resize(760, 360)
    win._manual = True
    app.processEvents()
    kept = (win.width(), win.height())
    p2 = dict(payload)
    p2["scale"] = 2.0
    win.apply(p2)
    app.processEvents()
    check("尺寸保持不变", (win.width(), win.height()) == kept,
          f"{kept} → {win.width()}×{win.height()}")
    win.reset_size()
    app.processEvents()
    from ui.display_window import BASE_W as _BW
    check("重置后回到服务端尺寸", win.width() == int(_BW * 2.0),
          f"{win.width()}")

    print("[8] 缩放手柄热区")
    win.resize(400, 196)
    app.processEvents()
    check("右下角命中", win._in_grip(QPoint(392, 190)) is True)
    check("左上角不命中", win._in_grip(QPoint(6, 6)) is False)

    print("[9] 右键菜单要压在自己上面")
    from PySide6.QtWidgets import QMenu
    from core.menu_util import mark_topmost

    m = QMenu()
    mark_topmost(m)
    check("菜单带 topmost 标记",
          bool(m.windowFlags() & Qt.WindowStaysOnTopHint))
    check("菜单弹出期间不重新置顶", win._menu_open is False)
    win._menu_open = True
    win._keep_top()                      # 不该抛异常，也不该抢层级
    check("_keep_top 在菜单期让路", True)
    win._menu_open = False
    print("[9a] 演讲端右键菜单不提供更换后台地址")
    import ui.display_window as display_ui
    original_popup = display_ui.popup_menu
    menu_labels: list[str] = []
    try:
        display_ui.popup_menu = lambda menu, _pos: menu_labels.extend(
            action.text() for action in menu.actions())
        win.contextMenuEvent(type("MenuEvent", (), {"globalPos": lambda self: QPoint(10, 10)})())
    finally:
        display_ui.popup_menu = original_popup
    check("右键菜单没有更换后台地址", not any("更换后台地址" in label for label in menu_labels),
          str(menu_labels))
    print("[10] 设置窗「保存并关闭」真的改到真源上")
    from ui.settings_dialog import SettingsDialog

    live = Settings()                    # 后台那份真源
    live.default_minutes = 20
    dlg = SettingsDialog(live)
    got: list[dict] = []
    dlg.saved.connect(lambda d: got.append(d))
    dlg.sp_default.set_seconds(25 * 60)  # 20 分 → 25 分
    dlg._save()
    check("信号带出了新数据", len(got) == 1 and got[0]["default_minutes"] == 25.0,
          str(got))
    check("对话框改的是副本，真源还没动", live.default_minutes == 20,
          str(live.default_minutes))
    live.update(got[0])                  # 控制端就是这么搬回去的
    check("搬回真源后生效", abs(live.default_minutes - 25) < 0.01,
          str(live.default_minutes))

    e2 = TimerEngine(live)
    e2.speakers = [Speaker("张主任", "专题", 0)]     # 0 分 = 跟随缺省
    check("配额跟着变 25 分", round(e2.quota) == 1500, str(e2.quota))
    check("显示数字是 25:00", e2.display_payload()["text"] == "25:00",
          e2.display_payload()["text"])

    print("[11] 「全部改为跟随本场」")
    e3 = TimerEngine(live)
    e3.speakers = [Speaker("A", "", 20), Speaker("B", "", 15)]
    fired: list[int] = []
    dlg2 = SettingsDialog(live)
    dlg2.follow_all.connect(lambda: fired.append(1))
    dlg2.btn_apply_all.click()
    check("发出清空单独时长的请求", fired == [1], str(fired))
    for sp in e3.speakers:               # 控制端收到的处理：全部归零 = 跟随本场
        sp.minutes = 0.0
    check("全部跟随本场", [s.minutes for s in e3.speakers] == [0.0, 0.0],
          str([s.minutes for s in e3.speakers]))
    check("配额回到本场 25 分", round(e3.quota) == 1500, str(e3.quota))

    print("[11b] 主持台：本场时长输入框 + 已连接客户端")
    from ui.control import ControlWindow

    ec = TimerEngine(Settings())
    ec.speakers = [Speaker("A", "", 0), Speaker("B", "", 0)]
    cw = ControlWindow(ec)
    gotdur: list[float] = []
    cw.duration_changed.connect(gotdur.append)
    cw.set_duration(25)
    check("回填不触发信号", gotdur == [], str(gotdur))
    cw.sp_duration.setValue(28)
    check("改时长发信号", gotdur == [28.0], str(gotdur))
    check("讲者列表标「本场」", "本场" in cw.list.item(0).text(), cw.list.item(0).text())

    cw.set_clients([{"ip": "192.168.8.71", "role": "display", "role_label": "演讲端",
                     "name": "PROJ-PC", "age": 0.4}])
    txt = cw.lbl_clients.text()
    check("显示客户端 IP", "192.168.8.71" in txt, txt)
    check("显示身份和机器名", "演讲端" in txt and "PROJ-PC" in txt, txt)
    check("右上角有计数", cw.lbl_conn.text() == "1 个", cw.lbl_conn.text())
    a_id, b_id = "a" * 32, "b" * 32
    cw.set_clients([{"ip": "192.168.8.71", "id": a_id, "role": "display",
                     "name": "PROJ-PC", "remaining_text": "20:00"}])
    check("演讲端列表仅一台", cw.client_list.count() == 1)
    issued: list[tuple[str, str, float]] = []
    cw.client_command.connect(lambda ident, action, minutes: issued.append((ident, action, minutes)))
    cw.client_list.setCurrentRow(0)
    check("客户端独立时长框隐藏", cw.client_minutes.isHidden())
    base = ec.snapshot()
    cw.update_view(base)
    check("选择演讲端后大数字与本场一致", cw.lbl_time.text() == base["remaining_text"])
    check("已连接演讲端明确标识共用本场", "本场同步计时" in cw.lbl_speaker.text())
    cw._client_action("start")
    cw._client_action("pause")
    cw._client_action("reset")
    check("客户端控制发往同一台", issued == [(a_id, action, 0.0)
          for action in ("start", "pause", "reset")], str(issued))
    cw.set_clients([{"ip": "192.168.8.72", "id": "c" * 32, "role": "display",
                     "name": "PROJ-PC", "remaining_text": "20:00"}])
    check("连上演讲端后自动选中", cw.client_list.currentRow() == 0)
    check("自动选中后控制项可用", cw.client_mode.isEnabled())

    cw.set_clients([{"ip": "192.168.8.71", "id": a_id, "role": "display", "mode": "manual",
                     "name": "PROJ-PC", "page": 6, "page_total": 22}])
    check("单端模式回填后台手动", cw.client_mode.currentData() == "manual")
    cw.client_mode.setCurrentIndex(0)
    check("切回跟随PPT发命令", issued[-1] == (a_id, "mode", 0.0), str(issued[-1]))
    cw.set_clients([])
    cw.update_view(base)
    check("断开客户端后粉色框回到本场倒计时", cw.lbl_time.text() == base["remaining_text"]
          and cw.lbl_speaker.text() == (base.get("name") or "未选择讲者"), cw.lbl_time.text())
    check("没客户端就提示", "还没有客户端" in cw.lbl_clients.text(), cw.lbl_clients.text())
    check("控制端没有悬浮窗按钮",
          not hasattr(cw, "btn_overlay"), str(hasattr(cw, "btn_overlay")))
    from PySide6.QtWidgets import QPushButton, QLabel
    buttons = [b.text() for b in cw.findChildren(QPushButton)]
    update_signals = []
    cw.update_requested.connect(lambda: update_signals.append(True))
    next(b for b in cw.findChildren(QPushButton) if b.text() == "检查更新").click()
    check("后台主窗口有检查更新按钮且发出信号", len(update_signals) == 1)
    from core.paths import ReleaseChecker
    from ui.dialogs import CardDialog, ProgressCard
    dialogs = []
    original_exec = CardDialog.exec
    def capture_card(dialog):
        dialogs.append((dialog._title_text, dialog._body.text(), dialog._meta.text() if dialog._meta else "",
                        [b.text() for b in dialog._buttons], dialog.styleSheet()))
        return 0
    CardDialog.exec = capture_card
    try:
        checker = object.__new__(ReleaseChecker)
        checker.window = cw
        checker.release = None
        checker.last_error = "更新服务尚未就绪。"
        checker.last_check_at = "2026-11-17 16:40"
        checker._show_dialog()
        checker.release = {"version": "0.9.9", "notes": "增加说明",
                           "url": "https://www.cgagi.cn/api.php?action=ppt-release-download&file=ppt-clock-"
                                  + "a" * 24 + ".zip", "sha256": "f" * 64}
        checker._show_dialog()
    finally:
        CardDialog.exec = original_exec
    check("弹窗改用自绘深色卡片", len(dialogs) == 2
          and all("#141922" in item[4] and "QMessageBox" not in item[4] for item in dialogs))
    check("无新版弹窗显示当前版本与检查时间",
          "当前版本" in dialogs[0][1] and "最近检查：2026-11-17 16:40" in dialogs[0][1], dialogs[0][1])
    check("有新版弹窗显示版本对比与更新说明",
          "发现新版本 v0.9.9" in dialogs[1][0] and "增加说明" in dialogs[1][2], str(dialogs[1]))
    check("有新版弹窗只有一个更新入口",
          dialogs[1][3] == ["立即更新", "稍后"], str(dialogs[1][3]))
    from PySide6.QtCore import Qt as _Qt
    from PySide6.QtWidgets import QWidget as _QWidget
    top = _QWidget()
    top.setWindowFlag(_Qt.WindowStaysOnTopHint, True)
    floating = CardDialog(top, title="管理验证", text="口令", kind="info")
    floating.add_input(password=True)
    check("计时牌上的弹窗会跟着置顶",
          bool(floating.windowFlags() & _Qt.WindowStaysOnTopHint))
    plain = CardDialog(cw, title="普通", text="x")
    check("普通窗口上的弹窗不强制置顶",
          not bool(plain.windowFlags() & _Qt.WindowStaysOnTopHint))

    progress = ProgressCard(cw, text="正在下载升级包…")
    progress.set_status("正在校验", 55)
    check("进度卡片能更新文案与进度", progress._body.text() == "正在校验"
          and progress._bar.value() == 55)
    check("后台不再显示四个加减时按钮",
          not any(b in ("-5 分", "-1 分", "+1 分", "+5 分") for b in buttons), str(buttons))
    labels = [label.text() for label in cw.findChildren(QLabel)]
    check("后台显示作者和版本号",
          any("作者 cgagi.cn" in label and "版本号 v0.1.25" in label for label in labels), str(labels))
    cw.update_view(dict(ec.snapshot(), remaining=-2.0, level="over"))
    check("后台超时数字高对比背景", "#B41420" in cw.lbl_time.styleSheet()
          and "#FFF4CE" in cw.lbl_time.styleSheet())
    cw.update_view(ec.snapshot())
    check("后台恢复普通样式", "background:transparent" in cw.lbl_time.styleSheet())
    zero_agenda = TimerEngine(Settings(default_minutes=1))
    zero_agenda.elapsed = 65.0
    cw.update_view(zero_agenda.snapshot())
    check("无讲者的全场剩余按本场时长减已用", cw.kpi_agenda.text() == "-00:05",
          cw.kpi_agenda.text())
    cw.update_view(dict(ec.snapshot(), page=6, page_total=22))
    check("后台显示PPT总页数、已讲、剩余页数", all(x in cw.lbl_page_stats.text()
          for x in ("总页数 22", "已演讲 6", "剩余 16")), cw.lbl_page_stats.text())
    cw.update_view(dict(ec.snapshot(), page=0, page_total=22))
    check("未放映时页数不误计已演讲", "尚未开始放映" in cw.lbl_page_stats.text())
    cw.showNormal()
    app.processEvents()
    cw.set_always_on_top(True)
    app.processEvents()
    check("后台可置顶", bool(cw.windowFlags() & Qt.WindowStaysOnTopHint) and cw.btn_topmost.isChecked())
    check("置顶不把后台最小化", cw.isVisible() and not cw.isMinimized())
    cw.set_always_on_top(False)
    app.processEvents()
    check("后台可取消置顶", not bool(cw.windowFlags() & Qt.WindowStaysOnTopHint))
    check("取消置顶仍保持正常显示", cw.isVisible() and not cw.isMinimized())
    import control_app as ca
    route = object.__new__(ca.ControlApp)
    route.engine = ec
    route.win = cw
    ec.elapsed = 11.0
    cw.set_clients([{"ip": "192.168.8.71", "id": a_id, "role": "display", "name": "PROJ-PC"}])
    cw.client_list.setCurrentRow(0)
    ca.ControlApp.refresh(route)
    check("真实后台刷新选中端仍为本场真源", cw.lbl_time.text() == ec.snapshot()["remaining_text"])
    ec.elapsed = 13.0
    ca.ControlApp.refresh(route)
    check("本场走表后选中端大数字同步", cw.lbl_time.text() == ec.snapshot()["remaining_text"])
    ec.settings.count_up = True
    ca.ControlApp.refresh(route)
    check("正计时与演讲端显示口径一致", cw.lbl_time.text() == ec.display_payload()["text"],
          cw.lbl_time.text())
    ec.settings.count_up = False
    cw.set_clients([])
    ca.ControlApp.refresh(route)
    check("演讲端离线后真实刷新回到本场", cw.lbl_time.text() == ec.snapshot()["remaining_text"])
    print("[11b-2] 两组按钮操作同一计时真源")
    class _OneClient:
        def rows(self):
            return [{"id": a_id, "role": "display", "ip": "192.168.8.71"}]

    class _OneServer:
        clients = _OneClient()

    route.server = _OneServer()
    route.settings = ec.settings
    route.single_timer_mode = "ppt"
    route._clients_at = 0.0
    route._clients_key = ""
    route._ppt_cmd = None
    route._ppt_commands = []
    route._alert = None
    route._save_config = lambda: None
    cw.set_clients([{"id": a_id, "role": "display", "ip": "192.168.8.71"}])
    cw.client_list.setCurrentRow(0)
    cw._toggle()  # 右侧本场开始
    check("右侧开始驱动唯一引擎", ec.running and cw.lbl_time.text() == ec.snapshot()["remaining_text"])
    ca.ControlApp._on_client_command(route, a_id, "pause", 0.0)
    check("左侧暂停让右侧与演讲端同时暂停", not ec.running
          and cw.btn_start.text() == "开始" and ca.ControlApp._display_for_client(route, a_id)["running"] is False)
    ca.ControlApp._on_client_command(route, a_id, "start", 0.0)
    check("左侧开始让右侧与演讲端同时走表", ec.running
          and cw.btn_start.text() == "暂停" and ca.ControlApp._display_for_client(route, a_id)["running"])
    ca.ControlApp._on_client_command(route, b_id, "reset", 0.0)
    check("非活动端不能控制本场", ec.running)
    ca.ControlApp._on_client_command(route, a_id, "reset", 0.0)
    check("左侧重置同步本场和演讲端", not ec.running and ec.elapsed == 0.0
          and ca.ControlApp._display_for_client(route, a_id)["text"] == ec.snapshot()["remaining_text"])
    ca.ControlApp._on_client_command(route, a_id, "mode", 1.0)
    check("模式切换作用于唯一引擎", route.single_timer_mode == "manual")
    cw.close()

    print("[11c] 授权信息弹窗：内容和深色对比")
    import control_app as license_app
    from PySide6.QtWidgets import QDialog, QLabel
    original_status = license_app.licensing.installed_status
    original_exec = QDialog.exec
    captured: list[tuple[str, str]] = []
    QDialog.exec = lambda box: captured.append((" ".join(w.text() for w in box.findChildren(QLabel)),
                                                box.styleSheet())) or QDialog.Accepted
    license_stub = object.__new__(license_app.ControlApp)
    license_stub.win = None
    try:
        for info in ({"expires": "2027-12-31"}, {"expires": None}):
            license_app.licensing.installed_status = lambda data=info: (True, "已激活", data)
            license_app.ControlApp.show_license(license_stub)
    finally:
        license_app.licensing.installed_status = original_status
        QDialog.exec = original_exec
    check("授权弹窗显示截止日期", "截至 2027-12-31" in captured[0][0])
    check("授权弹窗显示剩余天数", "剩余 " in captured[0][0] and " 天（含今天）" in captured[0][0])
    check("永久授权不显示剩余天数", "剩余 " not in captured[1][0])
    check("授权信息不展示设备码和授权码", all("设备码" not in text and "PPT1." not in text
          for text, _ in captured))
    check("永久授权明确标记", "永久有效" in captured[1][0])
    check("授权弹窗背景和文字同为深色主题", all("#151A22" in css and "#E6EBF2" in css for _, css in captured))

    print("[12] 没放映时显示总页数")
    e4 = TimerEngine(Settings())
    e4.speakers = [Speaker("张主任", "", 20)]
    e4.on_ppt_state(False, 0, 22, "")
    p3 = e4.display_payload()
    win.apply(p3)
    app.processEvents()
    check("底部写「共 22 页」", "共 22 页" in win.lbl_sub.text(), win.lbl_sub.text())

    print("[13] 控制端把设置搬回真源（这条链路以前是断的）")
    import control_app as ca

    # 用真类的空壳实例，这样 _sync_engine_settings 等真逻辑都会跑到
    stub = object.__new__(ca.ControlApp)
    stub.settings = Settings()
    stub.settings.default_minutes = 20
    stub.engine = TimerEngine(stub.settings)
    stub.engine.speakers = [Speaker("张主任", "专题", 0)]
    calls = {"n": 0}
    stub.refresh = lambda: calls.__setitem__("n", calls["n"] + 1)

    old_file = ca.SETTINGS_FILE
    ca.SETTINGS_FILE = ROOT / "_tmp_settings.json"
    try:
        ca.ControlApp._on_settings_saved(stub, {"default_minutes": 25})
    finally:
        ca.SETTINGS_FILE = old_file
        (ROOT / "_tmp_settings.json").unlink(missing_ok=True)
    check("真源改到 25 分", abs(stub.settings.default_minutes - 25) < 0.01,
          str(stub.settings.default_minutes))
    check("引擎立刻读到 25 分", round(stub.engine.quota) == 1500, str(stub.engine.quota))
    check("界面刷新了一次", calls["n"] == 1, str(calls["n"]))
    password_dialog = SettingsDialog(Settings())
    password_dialog.display_exit_code.setText("test-pass-123")
    issued_settings: list[dict] = []
    password_dialog.saved.connect(issued_settings.append)
    password_dialog._save()
    check("演讲端管理口令仅保存摘要", bool(issued_settings)
          and "test-pass-123" not in str(issued_settings[0])
          and bool(issued_settings[0].get("display_exit_hash")))

    print("[14] 多屏：全屏铺哪块屏能指定、能夹在范围内")
    w2 = DisplayWindow(fullscreen=False, screen_index=0)
    screens = w2.screens()
    check("能枚举显示器", len(screens) >= 1, str(len(screens)))
    w2.set_screen(99)                     # 越界要夹住，不能崩
    check("屏幕编号被夹在范围内", 0 <= w2.screen_index < len(screens), str(w2.screen_index))
    if len(screens) > 1:
        w2.set_screen(1)
        check("能切到第二块屏", w2.screen_index == 1, str(w2.screen_index))
    check("屏幕描述带分辨率", "×" in w2.screen_label(), w2.screen_label())
    w2.close()

    print("[15] 演讲端断线自愈")
    import display_app as da

    class _Lbl:
        def setText(self, *_a) -> None:
            pass

    class _Win:
        lbl_name = _Lbl()

        def show_connecting(self) -> None:
            self.connecting = True

    stub2 = object.__new__(da.DisplayApp)
    stub2.server = "http://127.0.0.1:1"
    stub2.tag = ""
    stub2.win = _Win()
    stub2.cfg = {}
    stub2._pending = True
    stub2._pending_reply = None
    stub2._pending_at = time.monotonic() - 10      # 假装卡了 10 秒
    stub2._fails = 0
    stub2._connected = False
    stub2._rediscover_result = None
    stub2.nam = QNetworkAccessManager()
    stub2.nam.finished.connect(lambda r: da.DisplayApp._on_reply(stub2, r))

    before = stub2._pending_at
    da.DisplayApp._fetch(stub2)
    check("卡住的请求会被放行并发新请求",
          stub2._pending is True and stub2._pending_at > before,
          f"pending={stub2._pending}")
    deadline = time.monotonic() + 3.0       # 等传输超时（1.5s）把失败回调推上来
    while time.monotonic() < deadline and stub2._fails == 0:
        app.processEvents()
        time.sleep(0.02)
    check("请求失败会计数（不会一直挂）", stub2._fails >= 1 and stub2._pending is False,
          f"fails={stub2._fails} pending={stub2._pending}")

    saved = {"n": 0}
    old_save = da.save_cfg
    da.save_cfg = lambda _c: saved.__setitem__("n", saved["n"] + 1)
    try:
        stub2._rediscover_result = "http://192.168.1.50:8765"
        da.DisplayApp._poll_rediscover(stub2)
    finally:
        da.save_cfg = old_save
    check("发现新地址就切过去", stub2.server == "http://192.168.1.50:8765", stub2.server)
    check("发现新地址显示正在连接", getattr(stub2.win, "connecting", False))
    check("新地址会落盘", saved["n"] == 1, str(saved["n"]))
    stub2._rediscover_result = "http://192.168.1.50:8765"
    da.DisplayApp._poll_rediscover(stub2)
    check("同一个地址不重复落盘", saved["n"] == 1, str(saved["n"]))
    print("[15a] 手动更换后台地址不被旧搜索覆盖")
    original_get_text = da.prompt
    original_warn = da.notice
    original_fetch = da.DisplayApp._fetch
    previous_save = da.save_cfg
    fetches: list[str] = []
    da.prompt = lambda *_a, **_kw: "192.168.1.80:8765"
    da.notice = lambda *_a, **_kw: None
    da.DisplayApp._fetch = lambda obj: fetches.append(obj.server)
    da.save_cfg = lambda _cfg: saved.__setitem__("n", saved["n"] + 1)
    stub2._rediscover_result = "http://192.168.1.50:8765"
    stub2._pending_reply = None
    try:
        da.DisplayApp._change_server(stub2)
        check("手动地址即时切换并重连", stub2.server == "http://192.168.1.80:8765"
              and fetches == [stub2.server], str((stub2.server, fetches)))
        check("手动地址写入配置", stub2.cfg.get("server") == stub2.server
              and stub2.cfg.get("manual_server") is True and saved["n"] == 2, str(stub2.cfg))
        stub2._rediscover_result = "http://192.168.1.90:8765"
        da.DisplayApp._poll_rediscover(stub2)
        check("旧搜索不会覆盖手动地址", stub2.server == "http://192.168.1.80:8765"
              and stub2._rediscover_result is None, stub2.server)
        da.DisplayApp._try_rediscover(stub2)
        check("手动模式不会重新搜索", stub2._rediscover_result is None)
    finally:
        da.prompt = original_get_text
        da.notice = original_warn
        da.DisplayApp._fetch = original_fetch
        da.save_cfg = previous_save

    print("[15b] 同目录多开时主实例身份稳定，其他实例临时独立")
    import tempfile
    old_data_dir = da.paths.data_dir
    with tempfile.TemporaryDirectory() as working:
        da.paths.data_dir = lambda: Path(working)
        try:
            first = da.acquire_primary_instance()
            second = da.acquire_primary_instance()
            check("同目录首实例拿到独占身份锁", first is not None)
            check("第二实例无法复用首实例身份", second is None)
            if first:
                first.close()
            reopened = da.acquire_primary_instance()
            check("首实例退出后可再次使用持久身份", reopened is not None)
            if reopened:
                reopened.close()
        finally:
            da.paths.data_dir = old_data_dir

    saved = {"n": 0}
    original_save = da.save_cfg
    da.save_cfg = lambda _cfg: saved.__setitem__("n", saved["n"] + 1)
    try:
        stub2._instance_lock = None
        da.DisplayApp._save_cfg(stub2)
        check("临时副实例不覆盖持久配置", saved["n"] == 0)
        stub2._instance_lock = object()
        da.DisplayApp._save_cfg(stub2)
        check("主实例可以保存配置", saved["n"] == 1)
    finally:
        da.save_cfg = original_save

    print("[16] PPT 在投影那台时，翻页和响铃要能下发")
    import control_app as ca

    class FakeWatcher:
        presenting = False
        source = ""

        def __init__(self) -> None:
            self.sent = []

        def next_slide(self) -> None:
            self.sent.append("next")

        def prev_slide(self) -> None:
            self.sent.append("prev")

        def goto_end(self) -> None:
            self.sent.append("end")

        def blackout(self) -> None:
            self.sent.append("black")

    ctl = object.__new__(ca.ControlApp)
    ctl.watcher = FakeWatcher()
    ctl.settings = Settings()
    ctl.engine = TimerEngine(ctl.settings)
    ctl.engine.speakers = [Speaker("张主任", "", 20)]
    ctl._ppt_seq = 0
    ctl._ppt_cmd = None
    ctl._ppt_commands = []
    ctl._alert_seq = 0
    ctl._alert = None

    ca.ControlApp._slide_cmd(ctl, "next")
    check("本机没放映时下发翻页指令",
          (ctl._ppt_cmd or {}).get("cmd") == "next", str(ctl._ppt_cmd))
    payload = ca.ControlApp._display_with_cmd(ctl)
    check("显示数据带上指令", (payload.get("ppt_cmd") or {}).get("seq") == 1,
          str(payload.get("ppt_cmd")))

    ctl.watcher.presenting = True          # 本机就在放（COM 拿得到），应该只翻本机
    ctl.watcher.source = "WPS"
    ctl._ppt_cmd = None
    ca.ControlApp._slide_cmd(ctl, "prev")
    check("本机在放映就翻本机", ctl.watcher.sent == ["prev"] and ctl._ppt_cmd is None,
          f"{ctl.watcher.sent} {ctl._ppt_cmd}")

    ctl.watcher.source = "PDF"  # 本机全屏 PDF 也有方向键翻页路径
    ca.ControlApp._slide_cmd(ctl, "next")
    check("本机 PDF 交给本机窗口翻页", ctl.watcher.sent == ["prev", "next"]
          and ctl._ppt_cmd is None, str(ctl.watcher.sent))
    ctl.watcher.presenting = False
    ca.ControlApp._slide_cmd(ctl, "next")
    ca.ControlApp._slide_cmd(ctl, "prev")
    commands = ca.ControlApp._display_with_cmd(ctl).get("ppt_cmds") or []
    check("手机快速连点不丢跨机翻页", [c["cmd"] for c in commands][-2:] == ["next", "prev"],
          str(commands))
    ctl.watcher.presenting = False
    ctl.watcher.source = ""
    ctl._ppt_cmd = None

    old_play, old_beep = ca.sound.play, ca.sound.beep
    played = {"p": "", "b": 0}
    ca.sound.play = lambda p: played.__setitem__("p", p) or True
    ca.sound.beep = lambda: played.__setitem__("b", played["b"] + 1)
    try:
        ca.ControlApp._fire_alert(ctl, "end", "C:/fake/ding.wav")
        ca.ControlApp._fire_alert(ctl, "warn", "")
    finally:
        ca.sound.play, ca.sound.beep = old_play, old_beep
    check("本机也响一次", played["p"] == "C:/fake/ding.wav" and played["b"] == 1, str(played))
    payload = ca.ControlApp._display_with_cmd(ctl)
    alert = payload.get("alert") or {}
    check("显示数据带上响铃", alert.get("seq") == 2 and alert.get("kind") == "warn", str(alert))
    check("没配音频文件就不给链接", alert.get("url") == "", repr(alert.get("url")))

    check("配了音频文件就给出下载地址",
          ca.ControlApp._fire_alert(ctl, "warn", "C:/fake/ding.wav") is None
          and (ca.ControlApp._display_with_cmd(ctl).get("alert") or {}).get("url")
          == "/api/sound?kind=warn",
          str(ca.ControlApp._display_with_cmd(ctl).get("alert")))

    ctl._alert["at"] -= 5
    for queued in ctl._ppt_commands:
        queued["at"] -= 5
    payload = ca.ControlApp._display_with_cmd(ctl)
    check("过期事件不再下发", "alert" not in payload and "ppt_cmd" not in payload
          and "ppt_cmds" not in payload, str(sorted(payload)))

    print("[16b] 演讲端收到跨机指令会执行")
    dstub = object.__new__(da.DisplayApp)
    dstub.watcher = FakeWatcher()
    dstub._alert_seq = 0
    dstub._cmd_seq = 0
    dstub.server = "http://127.0.0.1:1"
    dstub.nam = QNetworkAccessManager()
    da.DisplayApp._handle_signals(dstub, {"ppt_cmd": {"seq": 3, "cmd": "next"}})
    check("演讲端执行翻页", dstub.watcher.sent == ["next"], str(dstub.watcher.sent))
    da.DisplayApp._handle_signals(dstub, {"ppt_cmd": {"seq": 3, "cmd": "prev"}})
    check("同一个 seq 不重复执行", dstub.watcher.sent == ["next"], str(dstub.watcher.sent))
    da.DisplayApp._handle_signals(dstub, {"ppt_cmds": [
        {"seq": 4, "cmd": "prev"}, {"seq": 5, "cmd": "next"}]})
    check("批量按顺序执行前后翻页", dstub.watcher.sent == ["next", "prev", "next"],
          str(dstub.watcher.sent))
    da.DisplayApp._handle_signals(dstub, {"ppt_cmd": {"seq": 6, "cmd": "black"}})
    check("新 seq 继续执行", dstub.watcher.sent == ["next", "prev", "next", "black"],
          str(dstub.watcher.sent))

    print("[17] 删讲者 / 重置能撤销")
    from ui.control import ControlWindow

    e5 = TimerEngine(Settings())
    e5.speakers = [Speaker("A", "", 20), Speaker("B", "", 15)]
    e5.index = 1
    e5.elapsed = 65.0
    cw2 = ControlWindow(e5)
    cw2.list.setCurrentRow(1)
    cw2._push_undo("删除")
    e5.speakers.pop(1)
    e5.index = 0
    cw2._do_undo()
    check("删除后能还原名单", [s.name for s in e5.speakers] == ["A", "B"],
          str([s.name for s in e5.speakers]))
    check("还原了当前讲者", e5.index == 1, str(e5.index))
    check("还原了已用时间", abs(e5.elapsed - 65.0) < 0.01, str(e5.elapsed))
    check("撤销按钮用完就收起", cw2.btn_undo.isHidden(), str(cw2.btn_undo.isHidden()))
    cw2._push_undo("重置")
    check("有可撤销操作时按钮出现", not cw2.btn_undo.isHidden())
    cw2._undo_at -= 31.0
    cw2._expire_undo()
    check("超过 30 秒自动失效", cw2._undo is None and cw2.btn_undo.isHidden())
    cw2.close()

    print("[18] 主持台主流程：计时 / 切讲者 / 导出")
    from core.timer_engine import warn_level
    e6 = TimerEngine(Settings())
    e6.speakers = [Speaker("张三", "", 10), Speaker("李四", "", 10), Speaker("王五", "", 10)]
    e6.index = 0
    cw3 = ControlWindow(e6)
    cw3.update_view(e6.snapshot())
    check("初始显示第一位讲者", "张三" in cw3.lbl_speaker.text(), cw3.lbl_speaker.text())
    check("初始按钮为开始", cw3.btn_start.text() == "开始", cw3.btn_start.text())

    cw3._toggle()
    check("点开始后进入计时", e6.running is True)
    e6.tick()
    cw3.update_view(e6.snapshot())
    check("计时中按钮变暂停", cw3.btn_start.text() == "暂停", cw3.btn_start.text())
    check("大数字跟着走", cw3.lbl_time.text() == e6.snapshot()["remaining_text"],
          cw3.lbl_time.text())

    cw3._toggle()
    check("再点一次暂停", e6.running is False)

    cw3._next()
    cw3.update_view(e6.snapshot())
    check("下一位切到李四", "李四" in cw3.lbl_speaker.text(), cw3.lbl_speaker.text())
    cw3._prev()
    cw3.update_view(e6.snapshot())
    check("上一位切回张三", "张三" in cw3.lbl_speaker.text(), cw3.lbl_speaker.text())

    e6.go(0)
    e6.elapsed = e6.quota - 20
    check("剩余不足进入告警", warn_level(e6.remaining, e6.quota) in ("warn", "danger"),
          f"{e6.remaining:.0f}/{e6.quota:.0f}={warn_level(e6.remaining, e6.quota)}")
    e6.elapsed = e6.quota - 0.5
    check("归零前进入 danger", warn_level(e6.remaining, e6.quota) == "danger",
          f"{e6.remaining:.1f}")
    e6.elapsed = e6.quota + 30
    check("超时标记为 over", warn_level(e6.remaining, e6.quota) == "over",
          f"{e6.remaining:.0f}")

    report = e6.report()
    check("用时报账包含所有讲者",
          all(name in report for name in ("张三", "李四", "王五")), report[:60])
    cw3.close()

    print("[18b] 输入弹窗与托盘版本号")
    from ui.dialogs import prompt as _prompt
    class _Answer:
        def __init__(self, text):
            self._text = text
        def text(self):
            return self._text
    captured = {}
    original_prompt_exec = CardDialog.exec
    def fake_prompt_exec(dialog):
        field = getattr(dialog, "_field", None)
        captured["has_field"] = field is not None
        captured["echo"] = field.echoMode() if field is not None else None
        dialog._pick(0)
        return 0
    CardDialog.exec = fake_prompt_exec
    try:
        dialog_parent = cw3
        answer = _prompt(dialog_parent, "管理验证", "请输入口令", password=True)
    finally:
        CardDialog.exec = original_prompt_exec
    check("输入弹窗带密码输入框",
          captured.get("has_field") is True
          and captured.get("echo") == QLineEdit.Password, str(captured))
    check("确认返回输入内容（空串也算确认）", answer == "")

    menu_stub = object.__new__(da.DisplayApp)
    menu_stub.qt = app
    menu_stub.win = win
    menu_stub.release_checker = type("R", (), {"show": lambda self: None})()
    da.DisplayApp._build_tray(menu_stub)
    labels = [action.text() for action in menu_stub.tray.contextMenu().actions()]
    from core.paths import APP_VERSION as _VERSION
    check("演讲端菜单显示版本号", any(_VERSION in text for text in labels), str(labels))
    check("版本号不可点击",
          any(action.text().startswith("版本") and not action.isEnabled()
              for action in menu_stub.tray.contextMenu().actions()), str(labels))
    # 透视/穿透状态下窗口收不到右键，托盘必须能把穿透关掉
    win.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    check("穿透开启后窗口不吃鼠标",
          win.testAttribute(Qt.WA_TransparentForMouseEvents) is True)
    # 菜单弹出前会同步勾选状态，模拟这一同步再取消勾选
    menu_stub.tray_click.setChecked(True)
    menu_stub.tray_click.setChecked(False)
    check("从托盘可以关掉穿透",
          win.testAttribute(Qt.WA_TransparentForMouseEvents) is False)
    win.setAttribute(Qt.WA_TransparentForMouseEvents, False)
    menu_stub.tray.hide()

    print("[21] 讲者管理窗口：编辑与排序")
    from ui.speaker_dialog import SpeakerDialog
    e7 = TimerEngine(Settings())
    e7.speakers = [Speaker("张三", "课题A", 0), Speaker("李四", "", 10), Speaker("王五", "", 0)]
    e7.index = 0
    cw4 = ControlWindow(e7)
    dlg = SpeakerDialog(cw4, e7)
    app.processEvents()
    check("表格列出全部讲者", dlg.table.rowCount() == 3, str(dlg.table.rowCount()))
    check("显示当前讲者状态", dlg.table.item(0, 4).text() == "进行中", dlg.table.item(0, 4).text())
    check("配额 0 显示跟随本场",
          dlg.table.cellWidget(0, 3).specialValueText() == "跟随本场")

    dlg.table.item(0, 1).setText("张三丰")
    app.processEvents()
    check("改姓名即时写回引擎", e7.speakers[0].name == "张三丰", e7.speakers[0].name)
    dlg.table.item(0, 2).setText("新课题")
    app.processEvents()
    check("改课题即时写回引擎", e7.speakers[0].title == "新课题", e7.speakers[0].title)

    dlg.table.cellWidget(1, 3).setValue(25)
    app.processEvents()
    check("改配额即时写回引擎", e7.speakers[1].minutes == 25, str(e7.speakers[1].minutes))

    dlg.table.selectRow(2)
    dlg._move(-1)
    app.processEvents()
    check("上移交换了顺序", [sp.name for sp in e7.speakers] == ["张三丰", "王五", "李四"],
          str([sp.name for sp in e7.speakers]))
    check("上移后当前讲者仍是张三丰", e7.index == 0, str(e7.index))

    dlg.table.selectRow(0)
    dlg._move(1)
    app.processEvents()
    check("下移后当前讲者跟着走", e7.index == 1 and e7.speakers[1].name == "张三丰",
          f"index={e7.index} name={e7.speakers[1].name}")

    dlg._add()
    app.processEvents()
    check("新增讲者进入表格", dlg.table.rowCount() == 4 and len(e7.speakers) == 4,
          str(dlg.table.rowCount()))

    dlg.table.selectRow(3)
    dlg._remove()
    app.processEvents()
    check("删除后表格与引擎一致",
          dlg.table.rowCount() == 3 and len(e7.speakers) == 3,
          f"{dlg.table.rowCount()}/{len(e7.speakers)}")

    dlg.table.selectRow(0)
    dlg._make_current()
    app.processEvents()
    check("设为当前生效", e7.index == 0, str(e7.index))
    dlg.close()
    cw4.close()

    print("[18e] 远程精确微调窗口位置")
    from ui.remote_window_dialog import RemoteWindowDialog as _RWD

    tune = object.__new__(da.DisplayApp)
    tune.qt = app
    tune.mode = "client"
    tune.cfg = {}
    tune._save_cfg = lambda: None
    tune.win = DisplayWindow(fullscreen=False)
    tune.win.resize(322, 127)
    tune.win.show()
    app.processEvents()
    tune.win.move(400, 300)
    app.processEvents()

    dlg_win = _RWD(None, "322×127", [400, 300])
    check("对话框带出当前位置",
          (dlg_win.spin_x.value(), dlg_win.spin_y.value()) == (400, 300),
          f"{dlg_win.spin_x.value()},{dlg_win.spin_y.value()}")
    dlg_win.spin_step.setValue(10)
    dlg_win._nudge(0, 1)          # 向下 10
    dlg_win._nudge(-1, 0)         # 向左 10
    check("微调按步长累加",
          (dlg_win.spin_x.value(), dlg_win.spin_y.value()) == (390, 310),
          f"{dlg_win.spin_x.value()},{dlg_win.spin_y.value()}")
    got_spec = []
    dlg_win.applied.connect(got_spec.append)
    dlg_win._apply()
    check("应用时带上绝对坐标",
          got_spec and got_spec[-1].get("x") == 390 and got_spec[-1].get("y") == 310,
          str(got_spec[-1:]))
    dlg_win.close()

    def _picked(dialog) -> list[str]:
        return [b.text() for b, w, h in dialog._presets if "38D39F" in b.styleSheet()]

    preset_dlg = _RWD(None, "322×127", [400, 300])
    check("打开时命中中号预设", _picked(preset_dlg) == ["中 322×127"], str(_picked(preset_dlg)))
    preset_dlg._use_preset(620, 244)
    check("点大号后高亮跟着走", _picked(preset_dlg) == ["大 620×244"], str(_picked(preset_dlg)))
    preset_dlg.spin_w.setValue(500)
    check("自定义尺寸不再高亮预设", _picked(preset_dlg) == [], str(_picked(preset_dlg)))
    preset_dlg.close()

    # 带屏幕编号 + 精确坐标时，不能被"切屏居中"覆盖
    tune._apply_remote_window({"w": 170, "h": 82, "x": 900, "y": 700, "screen": 0})
    app.processEvents()
    check("精确坐标不被切屏居中覆盖",
          (tune.win.x(), tune.win.y()) == (900, 700),
          f"{tune.win.x()},{tune.win.y()}")

    tune._apply_remote_window({"w": 322, "h": 127, "x": 390, "y": 310})
    app.processEvents()
    check("演讲端精确落点生效",
          (tune.win.x(), tune.win.y()) == (390, 310),
          f"{tune.win.x()},{tune.win.y()}")
    tune.win.close()

    print("[18d] 主持台远程调整演讲端窗口")
    from PySide6.QtGui import QGuiApplication as _QGui

    remote = object.__new__(da.DisplayApp)
    remote.qt = app
    remote.mode = "client"
    remote.cfg = {}
    remote._save_cfg = lambda: None
    remote.win = DisplayWindow(fullscreen=False)
    remote.win.resize(170, 82)
    remote.win.show()
    app.processEvents()

    remote._apply_remote_window({"w": 620, "h": 244, "pos": "tl", "screen": 0})
    app.processEvents()
    check("远程改尺寸生效",
          (remote.win.width(), remote.win.height()) == (620, 244),
          f"{remote.win.width()}x{remote.win.height()}")
    area = _QGui.screens()[0].availableGeometry()
    check("远程改位置生效（左上角）",
          abs(remote.win.x() - area.left()) <= 2 and abs(remote.win.y() - area.top()) <= 2,
          f"{remote.win.x()},{remote.win.y()} vs {area.left()},{area.top()}")

    remote._apply_remote_window({"w": 322, "h": 127, "pos": "br", "screen": 0})
    app.processEvents()
    check("右下角对齐",
          abs((remote.win.x() + remote.win.width()) - (area.left() + area.width())) <= 4,
          f"{remote.win.x()}+{remote.win.width()} vs {area.left() + area.width()}")

    remote._window_seq = 0
    remote._alert_seq = 0
    remote._cmd_seq = 0
    remote._handle_signals({"window": {"seq": 5, "w": 900, "h": 354, "pos": "c", "screen": 0}})
    app.processEvents()
    check("远程指令被执行", remote.win.width() == 900, str(remote.win.width()))
    remote._apply_remote_window({"w": 170, "h": 82, "pos": "c", "screen": 0})
    remote._handle_signals({"window": {"seq": 5, "w": 620, "h": 244, "pos": "c", "screen": 0}})
    app.processEvents()
    check("同一条指令不重复执行", remote.win.width() == 170, str(remote.win.width()))
    remote.win.close()

    print("[18c] 主持台能看到演讲端窗口尺寸")
    size_app = object.__new__(da.DisplayApp)
    size_app.client_id = "f" * 32
    size_app.host = "PROJ-PC"
    size_win = DisplayWindow(fullscreen=False)
    size_win.resize(322, 127)
    size_win.show()
    app.processEvents()
    size_app.win = size_win
    da.DisplayApp._refresh_tag(size_app)
    check("上报参数里带尺寸", "&w=322&h=127" in size_app.tag, size_app.tag)

    size_win.resize(620, 244)
    app.processEvents()
    da.DisplayApp._refresh_tag(size_app)
    check("改尺寸后参数跟着变", "&w=620&h=244" in size_app.tag, size_app.tag)

    cw_size = ControlWindow(TimerEngine(Settings()))
    cw_size.set_clients([{"ip": "192.168.2.40", "id": "f" * 32, "role": "display",
                          "name": "PROJ-PC", "remaining_text": "20:00",
                          "win_label": "620×244"}])
    row_text = cw_size.client_list.item(0).text()
    check("主持台列表显示尺寸", "620×244" in row_text, row_text)
    cw_size.close()
    size_win.close()

    print("[19c] 计时窗内右键菜单")
    from PySide6.QtWidgets import QPushButton as _PB

    qw = DisplayWindow(fullscreen=False)
    qw.resize(322, 127)
    qw.show()
    app.processEvents()
    qw.set_standalone(True)
    qw.popup_quick_menu(qw.mapToGlobal(QPoint(20, 20)))
    app.processEvents()
    labels = [b.text() for b in qw.quick.findChildren(_PB)]
    check("单机版菜单有开始计时", any("开始计时" in t for t in labels), str(labels[:4]))
    check("单机版菜单有设置本场时长", any("设置本场时长" in t for t in labels), str(labels[:6]))
    check("菜单包含尺寸预设", any("尺寸 中" in t for t in labels), str(labels))

    fired = []
    qw.standaloneToggle.connect(lambda: fired.append("toggle"))
    qw.quick._shown_at = 0          # 跳过 250ms 防误触
    qw.quick._choose("toggle")
    check("点菜单项会执行动作", fired == ["toggle"], str(fired))
    check("执行后菜单收起", qw.quick.isVisible() is False)

    qw._standalone = False
    qw.popup_quick_menu(qw.mapToGlobal(QPoint(20, 20)))
    app.processEvents()
    labels2 = [b.text() for b in qw.quick.findChildren(_PB)]
    check("联机时显示设置是灰的",
          any("由主持台统一控制" in t for t in labels2), str(labels2[:3]))
    qw.quick.hide()
    qw.close()

    print("[19b] 读秒时数字不能左右跳")
    from PySide6.QtGui import QFontMetrics as _FM
    from ui.display_window import DisplayWindow as _DW

    tick = _DW(fullscreen=False)
    tick.resize(322, 127)
    tick.show()
    app.processEvents()
    fm = _FM(tick._digits_font(40))
    widths = {d: fm.horizontalAdvance(d) for d in "0123456789"}
    check("十个数字等宽", len(set(widths.values())) == 1, str(widths))
    strings = ["20:00", "19:59", "11:11", "08:08", "00:00"]
    spans = {text: fm.horizontalAdvance(text) for text in strings}
    check("整串宽度不随数字变化", len(set(spans.values())) == 1, str(spans))
    tick.set_seconds(1200.0)
    app.processEvents()
    width_before = tick.lbl_time.width()
    tick.set_seconds(1111.0)
    app.processEvents()
    check("换数字后标签宽度不变", tick.lbl_time.width() == width_before,
          f"{width_before}->{tick.lbl_time.width()}")
    tick.close()

    print("[20] 单机版：只显示数字，操作走右键菜单")
    solo = DisplayWindow(fullscreen=False)
    solo.resize(640, 320)
    solo.show()
    app.processEvents()
    solo.set_standalone(True)
    app.processEvents()
    check("单机版不再有底部控制条", not hasattr(solo, "controls"))

    solo.apply({"remaining": 1200.0, "running": False, "name": "单机计时", "quota": 1200.0})
    app.processEvents()
    check("单机版只显示时间", solo.lbl_time.text() == "20:00", solo.lbl_time.text())
    check("单机版不显示讲者名", solo.lbl_name.text() == "", solo.lbl_name.text())
    check("单机版不显示副标题", solo.lbl_sub.text() == "", solo.lbl_sub.text())

    fired = []
    solo.standaloneToggle.connect(lambda: fired.append("toggle"))
    solo.standaloneReset.connect(lambda: fired.append("reset"))
    solo.standaloneAskMinutes.connect(lambda: fired.append("minutes"))
    solo.standaloneToggle.emit()
    solo.standaloneReset.emit()
    solo.standaloneAskMinutes.emit()
    check("右键动作信号可发出", fired == ["toggle", "reset", "minutes"], str(fired))

    menu = solo.build_menu()
    labels = [a.text() for a in menu.actions()]
    check("单机版菜单有开始计时", "开始计时" in labels, str(labels))
    check("单机版菜单有设置本场时长", any("设置本场时长" in t for t in labels), str(labels))
    check("单机版菜单有显示设置", "显示设置…" in labels, str(labels))
    style_actions = [a for a in menu.actions() if a.text() == "显示设置…"]
    check("单机版显示设置可点", bool(style_actions) and style_actions[0].isEnabled())

    solo._standalone = False
    menu2 = solo.build_menu()
    locked = [a for a in menu2.actions() if "显示设置" in a.text()]
    check("联机时显示设置是灰的", bool(locked) and not locked[0].isEnabled(),
          str([a.text() for a in menu2.actions()]))
    solo._standalone = True

    from ui.solo_style_dialog import SoloStyleDialog
    dlg_style = SoloStyleDialog(solo, {"fg": "#FFFFFF", "bg": "#000000", "opacity": 0.9})
    got = []
    dlg_style.changed.connect(got.append)
    dlg_style.slider.setValue(60)
    app.processEvents()
    check("透明度滑杆可改并广播", got and abs(got[-1]["opacity"] - 0.60) < 0.01, str(got[-1:]))
    dlg_style.close()

    solo._standalone = False
    solo.apply({"remaining": 900.0, "running": False, "name": "张三", "quota": 1200.0})
    app.processEvents()
    check("联机模式仍显示讲者名", solo.lbl_name.text() == "张三", solo.lbl_name.text())
    solo.close()

    import time as _time
    from core.timer_engine import TimerEngine as _TE, Speaker as _Sp
    solo_engine = _TE(Settings())
    solo_engine.speakers = [_Sp("单机计时", "", 20)]
    solo_engine.index = 0
    check("单机版初始剩余为设定时长",
          abs(solo_engine.remaining - 20 * 60) < 1, str(solo_engine.remaining))
    solo_engine.toggle()
    check("单机版可以开始计时", solo_engine.running is True)
    _time.sleep(0.15)
    solo_engine.tick()
    check("单机版走表生效", solo_engine.remaining < 20 * 60, str(solo_engine.remaining))
    solo_engine.pause()
    paused_at = solo_engine.remaining
    _time.sleep(0.15)
    solo_engine.tick()
    check("单机版暂停后不再走表", abs(solo_engine.remaining - paused_at) < 0.01,
          f"{paused_at}/{solo_engine.remaining}")
    solo_engine.reset_current(hard=True)
    check("单机版重置回满", abs(solo_engine.remaining - 20 * 60) < 1, str(solo_engine.remaining))
    solo_engine.speakers[0].minutes = 45
    solo_engine.reset_current(hard=True)
    check("单机版改时长后配额跟随", abs(solo_engine.remaining - 45 * 60) < 1, str(solo_engine.remaining))


    print("[22] 演讲端连不上后台要进单机版")
    from PySide6.QtCore import QTimer as _QT

    solo_app = object.__new__(da.DisplayApp)
    solo_app.qt = app
    solo_app.mode = "client"
    solo_app.engine = None
    solo_app._connected = False
    solo_app.cfg = {}
    solo_app._save_cfg = lambda: None
    solo_win = DisplayWindow(fullscreen=False)
    solo_win.resize(520, 260)
    solo_win.show()
    app.processEvents()

    class _Tray:
        def setToolTip(self, *_a): pass

    solo_app.win = solo_win
    solo_app.tray = _Tray()
    solo_app._standalone_timer = _QT()
    solo_app._standalone_retry = _QT()

    _orig_status = da.licensing.installed_status
    da.licensing.installed_status = lambda: (True, "已激活", {})
    try:
        solo_app._maybe_standalone()
    finally:
        da.licensing.installed_status = _orig_status
    check("连不上后台时进入单机版", solo_app.mode == "standalone", str(solo_app.mode))
    check("单机版只剩数字", solo_win.lbl_name.text() == "")
    check("单机版显示设定时长", solo_win.lbl_time.text() == "20:00", solo_win.lbl_time.text())
    check("单机版引擎已就位", solo_app.engine is not None)
    # 单机版：每次放映都从头开始计时，退出放映回到设定时长
    class _Watcher:
        presenting = False
    solo_app.watcher = _Watcher()
    solo_app._solo_presenting = False
    solo_app._standalone_tick()
    check("未放映时不自动开始", solo_app.engine.running is False)

    quota = solo_app.engine.quota
    solo_app.watcher.presenting = True
    solo_app._standalone_tick()
    check("PPT 一开始放映就自动计时", solo_app.engine.running is True)
    check("放映开始时从头计时",
          abs(solo_app.engine.remaining - quota) < 2.0,
          f"{solo_app.engine.remaining}/{quota}")

    solo_app.engine.elapsed = 180.0
    solo_app.watcher.presenting = False
    solo_app._standalone_tick()
    check("退出放映后停表", solo_app.engine.running is False)
    check("退出放映回到设定时长",
          abs(solo_app.engine.remaining - quota) < 1.0,
          f"{solo_app.engine.remaining}/{quota}")
    check("退出后已用时间归零", solo_app.engine.elapsed == 0.0, str(solo_app.engine.elapsed))

    solo_app.engine.elapsed = 90.0
    solo_app.watcher.presenting = True
    solo_app._standalone_tick()
    check("再次放映重新从设定时长开始",
          abs(solo_app.engine.remaining - quota) < 2.0 and solo_app.engine.running is True,
          f"{solo_app.engine.remaining}/{quota}")

    solo_app._leave_standalone()
    check("发现后台后退回客户端模式",
          solo_app.mode == "client", str(solo_app.mode))
    solo_win.close()

    print("[19] 窗口跑到屏幕外要能拉回来")
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QGuiApplication
    from ui.display_window import centered_on_primary, rect_on_any_screen
    from core.settings import Settings as _S

    off = DisplayWindow(fullscreen=False)
    off.apply_geometry([-9000, -9000, 640, 360])
    check("屏幕外的旧坐标被拉回可见区域",
          rect_on_any_screen(off.geometry(), threshold=0.35), str(off.geometry().getRect()))
    off.close()

    normal = DisplayWindow(fullscreen=False)
    avail = QGuiApplication.primaryScreen().availableGeometry()
    good = [avail.x() + 60, avail.y() + 60, 640, 360]
    normal.apply_geometry(good)
    check("屏幕内的坐标保持不变",
          abs(normal.geometry().x() - good[0]) <= 2 and abs(normal.geometry().y() - good[1]) <= 2,
          str(normal.geometry().getRect()))
    normal.close()

    # 滚轮不能把窗口放大到超出屏幕，且要有上限
    big = DisplayWindow(fullscreen=False)
    big.show()
    for _ in range(40):
        big.scale = min(2.0, big.scale * 1.07)
        big.resize(int(300 * big.scale), int(132 * big.scale))
    big.clamp_to_screen()
    app.processEvents()
    screen_area = QGuiApplication.primaryScreen().availableGeometry()
    check("滚轮放大不超过 2 倍", big.scale <= 2.0, str(big.scale))
    check("窗口不会比屏幕还大",
          big.width() <= screen_area.width() and big.height() <= screen_area.height(),
          f"{big.width()}x{big.height()} vs {screen_area.width()}x{screen_area.height()}")

    big._manual = False
    big.remote_scale = 1.0
    big.reset_size()
    big.clamp_to_screen()
    app.processEvents()
    check("重置后回到默认尺寸", (big.width(), big.height()) == (170, 82),
          f"{big.width()}x{big.height()}")
    big.close()

    check("屏幕外判定正确", rect_on_any_screen(QRect(-9000, -9000, 400, 300)) is False)
    fixed = centered_on_primary(QRect(-9000, -9000, 400, 300))
    check("居中兜底落在主屏内", rect_on_any_screen(fixed, threshold=0.9), str(fixed.getRect()))

    tray_stub = object.__new__(da.DisplayApp)
    tray_stub.win = win
    da.DisplayApp._minimize_to_tray(tray_stub)
    check("最小化后计时牌隐藏", not win.isVisible())
    da.DisplayApp._restore_from_tray(tray_stub)
    app.processEvents()
    check("托盘恢复计时牌", win.isVisible())
    win._allow_close = True
    win.close()
    print()
    if fails:
        print(f"失败 {len(fails)} 项: {', '.join(fails)}")
        return 1
    print("界面测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
