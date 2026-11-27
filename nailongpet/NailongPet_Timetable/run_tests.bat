@echo off
rem 数据层测试（不需要显示器）
setlocal
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m unittest discover -s tests -v
pause
