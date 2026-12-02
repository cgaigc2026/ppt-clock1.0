@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 调试模式：控制台会显示日志，关掉窗口即退出。
python control_app.py
pause
