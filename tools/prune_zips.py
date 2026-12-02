"""清理本地生成的升级包：每组只留最新两份（当前 + 上一份）。

    python tools/prune_zips.py            # 只列出会删哪些，不动文件
    python tools/prune_zips.py --apply    # 真的删除

为什么留两份：最新那份是刚打出来待上传的，上一份用于回滚或对比，
更早的包服务器上已经有（或已作废），本地留着只占空间。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = [
    (ROOT.parent / "homepage", "upgrade-*.zip"),
    (ROOT / "dist-v0.1-timer-fixes", "PPT计时软件-*.zip"),
    (ROOT / "dist", "PPT计时软件-*.zip"),
]
KEEP = 2


def plan() -> list[tuple[Path, int]]:
    doomed: list[tuple[Path, int]] = []
    for folder, pattern in TARGETS:
        if not folder.is_dir():
            continue
        files = sorted(folder.glob(pattern), key=lambda item: item.stat().st_mtime, reverse=True)
        for stale in files[KEEP:]:
            doomed.append((stale, stale.stat().st_size))
    return doomed


def main() -> int:
    apply = "--apply" in sys.argv
    doomed = plan()
    if not doomed:
        print("没有需要清理的升级包（每组都只有两份或更少）。")
        return 0
    total = sum(size for _path, size in doomed)
    for path, size in doomed:
        print(f"  {'删除' if apply else '将删除'}  {path.relative_to(ROOT.parent)}  {size / 1048576:.1f} MB")
    print(f"\n共 {len(doomed)} 个，合计 {total / 1048576:.1f} MB")
    if not apply:
        print("这是预演；确认无误后加 --apply 执行。")
        return 0
    for path, _size in doomed:
        try:
            path.unlink()
        except OSError as exc:
            print(f"  删除失败 {path.name}: {exc}")
    print("已删除。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
