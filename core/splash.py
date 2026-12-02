"""启动画面控制。

单文件 exe 每次启动都要先解包，6-10 秒内看不到任何窗口，客户会以为双击没反应。
打包时用 PyInstaller 的 --splash 先显示一张图，窗口就绪后调用 close() 收起。

源码运行时没有 pyi_splash 模块，这里全部吞掉异常，不影响调试。
"""

from __future__ import annotations


def text(message: str) -> None:
    try:
        import pyi_splash  # type: ignore

        pyi_splash.update_text(message)
    except Exception:  # noqa: BLE001
        pass


def close() -> None:
    try:
        import pyi_splash  # type: ignore

        pyi_splash.close()
    except Exception:  # noqa: BLE001
        pass
