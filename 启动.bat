@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 优先跑打包好的 exe（不依赖本机 Python，也不会一闪而过）
if exist "dist\计时后台.exe" (
    start "" "dist\计时后台.exe"
    exit /b 0
)

rem 没有 exe 才退回源码运行
python -c "import PySide6" >nul 2>&1
if errorlevel 1 (
    echo 没找到 dist\计时后台.exe，且本机缺少依赖。
    echo 请先打包：python build.py
    echo 或装依赖：python -m pip install -i https://mirrors.aliyun.com/pypi/simple -r requirements.txt
    pause
    exit /b 1
)

start "" pythonw control_app.py
exit /b 0
