@echo off
chcp 65001 >nul
rem 一个入口：桌宠 + 课表 + 资料库 + 对话（右键奶龙选）
setlocal
cd /d "%~dp0"
set "PYW=%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
set "PYTHONDONTWRITEBYTECODE=1"
start "" "%PYW%" "%~dp0run_all.py"
