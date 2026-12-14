@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动布料色卡色号对照库...
python server.py --open
pause
