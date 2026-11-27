@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto use_venv
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo [NailongPet] Python 3 was not found.
set "EXIT_CODE=1"
goto finish
:use_venv
".venv\Scripts\python.exe" launch.py %*
set "EXIT_CODE=%errorlevel%"
goto finish
:use_py
py -3 launch.py %*
set "EXIT_CODE=%errorlevel%"
goto finish
:use_python
python launch.py %*
set "EXIT_CODE=%errorlevel%"
goto finish
:finish
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [NailongPet] 启动失败，退出码 %EXIT_CODE%。
    pause
)
exit /b %EXIT_CODE%
