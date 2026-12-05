@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 GTNH 私货模组更新器...
python server.py --port 8765
pause
