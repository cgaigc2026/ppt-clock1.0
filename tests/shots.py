"""离屏截图，用于检查界面布局。不参与正常运行。

    python tests/shots.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer
from PySide6.QtGui import QPixmap, QPainter, QColor, QFont
from PySide6.QtWidgets import QApplication

from core.settings import Settings
from core.timer_engine import TimerEngine, Speaker
from ui.overlay import Overlay
from ui.control import ControlWindow
from ui.display_window import DisplayWindow
from ui.settings_dialog import SettingsDialog

OUT = ROOT / "_shots"
OUT.mkdir(exist_ok=True)


def compose(pix: QPixmap, bg="#101820") -> QPixmap:
    out = QPixmap(pix.size())
    out.fill(QColor(bg))
    p = QPainter(out)
    p.drawPixmap(0, 0, pix)
    p.end()
    return out


def sample_engine(settings: Settings) -> TimerEngine:
    e = TimerEngine(settings)
    e.speakers = [
        Speaker(name="张主任", title="子宫内膜异位症诊治进展", minutes=20, actual=1215, done=True),
        Speaker(name="李医生", title="疑难病例讨论", minutes=10),
        Speaker(name="王护士长", title="围手术期护理要点", minutes=12),
    ]
    e.index = 1
    e.elapsed = 188.4
    e.page, e.page_total = 5, 28
    e.presenting = True
    e.ppt_source = "PowerPoint"
    e.running = True
    return e


def main() -> None:
    app = QApplication(sys.argv)
    settings = Settings()
    settings.set_file_duration("子宫内膜异位症", 20)
    settings.set_file_duration("疑难病例讨论", 10)
    engine = sample_engine(settings)

    # --- 悬浮窗：正常 / 警示 / 超时 ---
    ov = Overlay()
    ov.show()
    for tag, elapsed in (("ok", 120.0), ("warn", 520.0), ("over", 660.0)):
        engine.elapsed = elapsed
        ov.apply(engine.display_payload())
        app.processEvents()
        compose(ov.grab()).save(str(OUT / f"overlay_{tag}.png"))
    print("overlay ok")

    # --- 演讲端：窗口模式 ---
    engine.elapsed = 188.4
    dw = DisplayWindow(fullscreen=False)
    dw.show()
    dw.apply(engine.display_payload())
    app.processEvents()
    compose(dw.grab()).save(str(OUT / "display_window.png"))
    print("display window ok")

    # --- 演讲端：同一份数据，三种窗口尺寸（验证字号等比自适应） ---
    for tag, w, h in (("s", 260, 128), ("l", 620, 300), ("xl", 900, 440)):
        dw.resize(w, h)
        app.processEvents()
        compose(dw.grab()).save(str(OUT / f"display_size_{tag}.png"))
    dw.resize(400, 196)
    print("display sizes ok")

    # --- 演讲端：全屏模式（和真实启动顺序一致：构造时就全屏） ---
    dw2 = DisplayWindow(fullscreen=True)
    dw2.apply(engine.display_payload())
    dw2.show()
    app.processEvents()
    compose(dw2.grab(), bg="#0E1117").save(str(OUT / "display_fullscreen.png"))
    dw2.close()
    print("display fullscreen ok")

    # --- 主持台 ---
    win = ControlWindow(engine)
    win.set_url("http://192.168.8.71:8765", True)
    win.reload_list()
    win.update_view(engine.snapshot())
    win.resize(1060, 660)
    win.show()
    app.processEvents()
    win.grab().save(str(OUT / "control.png"))
    print("control ok")

    # --- 设置窗口 ---
    dlg = SettingsDialog(settings)
    dlg.show()
    app.processEvents()
    dlg.grab().save(str(OUT / "settings.png"))
    print("settings ok")

    QTimer.singleShot(120, app.quit)
    app.exec()


if __name__ == "__main__":
    main()
