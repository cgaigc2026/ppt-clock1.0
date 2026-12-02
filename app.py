"""兼容入口：以前双击跑的就是这个，现在直接转给后台控制端。

正式分发请用 control_app.py（打包成「后台控制端」exe，见 build.py）。
"""

import sys

from control_app import main

if __name__ == "__main__":
    sys.exit(main())
