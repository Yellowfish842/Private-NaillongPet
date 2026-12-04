@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0nailongpet"

if exist ".venv\Scripts\python.exe" goto use_venv
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
where python3 >nul 2>nul
if not errorlevel 1 goto use_python3

echo [NailongPet] Python 3 was not found.
echo 请先安装 Python 3，然后重新双击本文件。
pause
exit /b 1

:use_venv
set "PY_CMD=.venv\Scripts\python.exe"
goto run_app

:use_py
set "PY_CMD=py -3"
goto run_app

:use_python
set "PY_CMD=python"
goto run_app

:use_python3
set "PY_CMD=python3"

:run_app
%PY_CMD% launch.py %*
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" pause
exit /b %EXIT_CODE%
