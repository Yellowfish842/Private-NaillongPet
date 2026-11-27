@echo off
chcp 65001 >nul
rem 只打开课表面板，不启动桌宠（第一次先用这个看效果）
setlocal
cd /d "%~dp0"
set "PYW=%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
set "PYTHONDONTWRITEBYTECODE=1"
start "" "%PYW%" -m timetable.panel
if errorlevel 1 pause
