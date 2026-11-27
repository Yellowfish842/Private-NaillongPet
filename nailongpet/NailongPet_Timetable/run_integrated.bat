@echo off
chcp 65001 >nul
rem 启动奶龙桌宠，并把课表接进去：右键奶龙 -> 课表
setlocal
cd /d "%~dp0"
set "PYW=%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
set "PYTHONDONTWRITEBYTECODE=1"
start "" "%PYW%" -m timetable.integrate
if errorlevel 1 pause
