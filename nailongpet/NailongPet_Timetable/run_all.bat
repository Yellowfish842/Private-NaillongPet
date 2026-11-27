@echo off
chcp 65001 >nul
rem 一个入口：桌宠 + 课表 + 资料库 + 对话（右键奶龙选）
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
if exist "%~dp0..\.venv\Scripts\python.exe" goto use_venv
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo [NailongPet] Python 3 was not found.
set "EXIT_CODE=1"
goto finish
:use_venv
"%~dp0..\.venv\Scripts\python.exe" "%~dp0run_all.py" %*
set "EXIT_CODE=%errorlevel%"
goto finish
:use_py
py -3 "%~dp0run_all.py" %*
set "EXIT_CODE=%errorlevel%"
goto finish
:use_python
python "%~dp0run_all.py" %*
set "EXIT_CODE=%errorlevel%"
goto finish
:finish
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [NailongPet] 启动失败，退出码 %EXIT_CODE%。
    pause
)
exit /b %EXIT_CODE%
