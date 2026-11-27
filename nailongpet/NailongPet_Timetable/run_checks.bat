@echo off
rem 自检三件套：界面像素核对 + 接入桌宠 + AI 识别（用本机假服务，不花 token）
setlocal
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"
echo ==== 数据层测试 ====
"%PY%" -m unittest discover -s tests
echo.
echo ==== 面板像素自检 ====
"%PY%" tools\gui_check.py
echo.
echo ==== 接入自检（会短暂弹出桌宠）====
"%PY%" tools\integration_check.py
echo.
echo ==== AI 识别自检（本机假服务，不联网）====
"%PY%" tools\ai_check.py
pause
