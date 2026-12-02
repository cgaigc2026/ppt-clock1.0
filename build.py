"""打包成两个独立的 exe。

    python build.py

产出：
    dist/计时后台.exe    后台控制端（主持席跑，起服务、管计时）
    dist/演讲端.exe      演讲端（接投影那台跑，只显示）

两个都是单文件，目标机器不需要装 Python / PySide6。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DIST = Path(os.environ.get("PPT_CLOCK_DIST", str(ROOT / "dist")))
BUILD = ROOT / "build"
ICONS = {"计时后台": ROOT / "assets" / "control.ico",
         "演讲端": ROOT / "assets" / "display.ico"}
SPLASH = ROOT / "assets" / "splash.png"

TARGETS = [
    {
        "script": "control_app.py",
        "name": "计时后台",
        "hidden": ["win32timezone", "win32com.client", "pythoncom"],
    },
    {
        "script": "display_app.py",
        "name": "演讲端",
        "hidden": ["PySide6.QtNetwork"],
    },
]


def make_icons() -> dict[str, Path]:
    """两套独立多尺寸 Windows 图标：蓝色控制台与珊瑚色投影倒计时。"""
    from PIL import Image, ImageDraw, ImageFont

    def font(size: int) -> ImageFont.FreeTypeFont:
        for path in ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/seguisb.ttf"):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
        return ImageFont.load_default()

    def render(kind: str) -> Image.Image:
        scale = 4
        im = Image.new("RGBA", (256 * scale, 256 * scale), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        def box(coords):
            return tuple(round(v * scale) for v in coords)
        if kind == "计时后台":
            d.rounded_rectangle(box((10, 10, 246, 246)), radius=48 * scale, fill="#1C365A")
            d.rounded_rectangle(box((25, 28, 231, 191)), radius=24 * scale,
                                fill="#F1F7FF")
            d.rounded_rectangle(box((25, 28, 231, 66)), radius=20 * scale,
                                fill="#60B5F8")
            d.rectangle(box((25, 48, 231, 66)), fill="#60B5F8")
            for x in (43, 55, 67):
                d.ellipse(box((x, 42, x + 6, 48)), fill="#1C365A")
            d.rounded_rectangle(box((43, 85, 97, 173)), radius=9 * scale,
                                fill="#D3E7FA")
            for y in (99, 121, 143):
                d.rounded_rectangle(box((53, y, 86, y + 9)), radius=4 * scale,
                                    fill="#458BC8")
            d.rounded_rectangle(box((112, 86, 211, 172)), radius=12 * scale,
                                fill="#1C365A")
            text = "20:00"
            f = font(31 * scale)
            b = d.textbbox((0, 0), text, font=f)
            d.text(((162 * scale) - (b[2] - b[0]) / 2,
                    (128 * scale) - (b[3] - b[1]) / 2 - b[1]), text,
                   fill="#FFFFFF", font=f)
            d.rounded_rectangle(box((71, 205, 185, 218)), radius=5 * scale,
                                fill="#A9D7FF")
        else:
            d.rounded_rectangle(box((10, 10, 246, 246)), radius=48 * scale,
                                fill="#EE744E")
            d.rounded_rectangle(box((30, 40, 226, 178)), radius=20 * scale,
                                fill="#FFF7EF")
            d.rounded_rectangle(box((43, 53, 213, 165)), radius=11 * scale,
                                fill="#26354C")
            text = "20:00"
            f = font(46 * scale)
            b = d.textbbox((0, 0), text, font=f)
            d.text(((128 * scale) - (b[2] - b[0]) / 2,
                    (109 * scale) - (b[3] - b[1]) / 2 - b[1]), text,
                   fill="#FFFFFF", font=f)
            d.rounded_rectangle(box((118, 178, 138, 204)), radius=4 * scale,
                                fill="#FFF7EF")
            d.rounded_rectangle(box((81, 204, 175, 217)), radius=6 * scale,
                                fill="#FFF7EF")
        return im.resize((256, 256), Image.Resampling.LANCZOS)

    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    for kind, path in ICONS.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        render(kind).save(path, format="ICO", sizes=sizes)
        print(f"图标已生成 {path.name}")
    return ICONS


def make_splash() -> Path:
    """启动画面：单文件 exe 每次启动要先解包 6-10 秒，先给用户一个反馈。"""
    from PIL import Image, ImageDraw, ImageFont

    scale = 2
    width, height = 520 * scale, 208 * scale
    im = Image.new("RGB", (width, height), "#0E1015")
    d = ImageDraw.Draw(im)

    def font(size: int, bold: bool = False):
        names = ("C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc",)
        for path in names:
            try:
                return ImageFont.truetype(path, size * scale)
            except OSError:
                continue
        return ImageFont.load_default()

    d.rounded_rectangle((0, 0, width - 1, height - 1), radius=18 * scale,
                        outline="#26313F", width=2 * scale)
    d.rounded_rectangle((36 * scale, 46 * scale, 92 * scale, 102 * scale),
                        radius=14 * scale, fill="#1C365A")
    d.text((52 * scale, 58 * scale), "20", fill="#60B5F8", font=font(20, True))
    d.text((112 * scale, 56 * scale), "PPT 计时主持台", fill="#EFF4FA", font=font(22, True))
    d.text((112 * scale, 96 * scale), "正在启动，首次打开需要几秒钟", fill="#9AA6B5", font=font(13))
    d.line((36 * scale, 150 * scale, 484 * scale, 150 * scale), fill="#232B38", width=2 * scale)
    d.text((36 * scale, 172 * scale), "请稍候…", fill="#7C8998", font=font(12))
    SPLASH.parent.mkdir(parents=True, exist_ok=True)
    im.save(SPLASH)
    print(f"启动画面已生成 {SPLASH.name}")
    return SPLASH


def build_one(target: dict, icon: Path | None) -> bool:
    import PyInstaller.__main__ as pyi

    args = [
        str(ROOT / target["script"]),
        "--name", target["name"],
        "--onefile",
        "--noconsole",
        "--noconfirm",
        "--clean",
        "--add-data", f"{WEB}{';' if sys.platform == 'win32' else ':'}web",
        "--distpath", str(DIST),
        "--workpath", str(BUILD),
        "--specpath", str(BUILD),
        "--paths", str(ROOT),
    ]
    # PyInstaller 的 --splash 依赖 tkinter，本机 Python 没带 tkinter，先不启用。
    # 启动画面图仍由 make_splash() 生成，换到带 tkinter 的构建环境后加回这一行即可：
    # if SPLASH.is_file():
    #     args += ["--splash", str(SPLASH)]
    if icon:
        separator = ";" if sys.platform == "win32" else ":"
        args += ["--icon", str(icon), "--add-data", f"{icon}{separator}assets"]
    for h in target["hidden"]:
        args += ["--hidden-import", h]

    print(f"\n===== 打包 {target['name']} =====")
    try:
        pyi.run(args)
    except SystemExit as exc:
        if exc.code not in (0, None):
            print(f"[fail] {target['name']} 失败（code={exc.code}）")
            return False
    except Exception as exc:                  # noqa: BLE001
        print(f"[fail] {target['name']} 异常：{exc}")
        return False

    exe = DIST / f"{target['name']}.exe"
    if exe.exists():
        size = exe.stat().st_size / 1024 / 1024
        print(f"[ok] {exe}  ({size:.1f} MB)")
        return True
    print(f"[fail] 没找到产物 {exe}")
    return False


def stop_running() -> None:
    """构建前先关掉正在运行的旧实例。

    Windows 下运行中的 exe 不能覆盖，之前为了绕开这个，每次构建都换个
    新目录（dist-v0.1.x），越堆越多。现在统一输出到 dist/，构建前先收尾。
    """
    import subprocess

    for name in ("计时后台", "演讲端"):
        try:
            subprocess.run(["taskkill", "/IM", f"{name}.exe", "/F"],
                           capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass


def main() -> int:
    # 私钥是发码凭据，只能留在所有者电脑；即使 pyinstaller 自动扫描也不能带进去。
    if (ROOT / "owner_private.pem").exists():
        print("[info] 私钥仅供 issue_license.py 使用，不加入任一 exe")
    # dist 可能含用户激活文件和会议配置；只覆盖 exe，不清空整个目录。
    DIST.mkdir(parents=True, exist_ok=True)
    stop_running()

    icons = make_icons()
    make_splash()
    import sign
    print(f"签名状态：{sign.describe()}")
    ok = True
    for target in TARGETS:
        built = build_one(target, icons[target["name"]])
        if built and sign.available():
            built = sign.sign(DIST / f"{target['name']}.exe")
        ok = built and ok

    print()
    if ok:
        print(f"打包完成，产物在 {DIST}：")
        for t in TARGETS:
            print(f"  {t['name']}.exe")
        print("\n用法：主持席跑「计时后台.exe」，投影那台跑「演讲端.exe」（会自动搜索后台）")
        return 0
    print("有目标打包失败，看上面日志")
    return 1


if __name__ == "__main__":
    sys.exit(main())
