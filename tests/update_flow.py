"""联调脚本：模拟旧客户端执行「程序内更新」。

不弹窗、不重启，只验证 下载 → 校验 → 替换 这条链路：
把 0.1.2 的两个 exe 放进临时目录当作旧安装，喂给它 0.1.3 的升级包，
跑完后检查目标文件是否换成了 0.1.3、旧文件是否留成 .old。

    python tests/update_flow.py <升级包路径>
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer                       # noqa: E402
from PySide6.QtNetwork import QNetworkAccessManager     # noqa: E402
from PySide6.QtWidgets import QApplication              # noqa: E402

from core import updater                                # noqa: E402
from core.paths import ReleaseChecker                   # noqa: E402
import ui.dialogs as dialogs                            # noqa: E402

OLD_DIR = ROOT / "_v012"
NAMES = ("计时后台.exe", "演讲端.exe")


def main(package: Path) -> int:
    target = Path(tempfile.mkdtemp(prefix="ppt-client-"))
    for name in NAMES:
        shutil.copy2(OLD_DIR / name, target / name)
    before = {name: updater.sha256_file(target / name) for name in NAMES}

    messages: list[tuple[str, str]] = []
    dialogs.notice = lambda parent, title, text, **kw: messages.append((title, text))
    dialogs.CardDialog.exec = lambda self: 0
    dialogs.ProgressCard.exec = lambda self: 0
    updater.restart_later = lambda *a, **k: False
    updater.app_dir = lambda: target

    app = QApplication.instance() or QApplication([])
    checker = object.__new__(ReleaseChecker)
    checker.window = None
    checker.manager = QNetworkAccessManager()
    checker._installing = False
    checker.release = {
        "version": "0.1.3",
        "notes": "联调用",
        "url": package.resolve().as_uri(),
        "sha256": updater.sha256_file(package),
    }

    checker.install()
    deadline = time.time() + 180
    while checker._installing and time.time() < deadline:
        app.processEvents()
        time.sleep(0.05)

    after = {name: updater.sha256_file(target / name) for name in NAMES}
    expected = updater.sha256_file(package)
    ok = True
    for name in NAMES:
        changed = after[name] != before[name]
        backup = target / (name + ".old")
        kept = backup.exists() and updater.sha256_file(backup) == before[name]
        print(f"{name}: 已替换={changed} 旧版备份={kept}")
        ok = ok and changed and kept
    for title, text in messages:
        print(f"[提示] {title}：{text}".replace("\n", " "))
    print("包摘要:", expected[:16], "…")
    shutil.rmtree(target, ignore_errors=True)
    if not ok:
        print("结论：更新链路失败")
        return 1
    print("结论：更新链路通过（下载 → 校验 → 替换 → 保留旧版备份）")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python tests/update_flow.py <升级包.zip>")
        raise SystemExit(2)
    raise SystemExit(main(Path(sys.argv[1])))
