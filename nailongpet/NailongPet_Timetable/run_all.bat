@echo off
chcp 65001 >nul
rem 一个入口：桌宠 + 课表 + 资料库 + 对话（右键奶龙选）
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
if exist "%~dp0..\.venv\Scripts\python.exe" goto use_venv
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
where python3 >nul 2>nul
if not errorlevel 1 goto use_python3
echo [NailongPet] Python 3 was not found.
echo 请先安装 Python 3，然后重新双击本文件。
set "EXIT_CODE=1"
goto finish

:use_venv
set PY_CMD="%~dp0..\.venv\Scripts\python.exe"
goto check_deps

:use_py
set "PY_CMD=py -3"
goto check_deps

:use_python
set "PY_CMD=python"
goto check_deps

:use_python3
set "PY_CMD=python3"
goto check_deps

:check_deps
%PY_CMD% -c "import PyQt5.QtWidgets, PyQt5.QtWebEngineWidgets, requests" >nul 2>nul
if not errorlevel 1 goto run_app

echo [NailongPet] 缺少运行依赖，正在自动安装，首次启动可能需要几分钟。
%PY_CMD% -m pip install -r "%~dp0..\NailongPet_Materials\requirements.txt"
if errorlevel 1 goto dependency_failed

:run_app
%PY_CMD% "%~dp0run_all.py" %*
set "EXIT_CODE=%errorlevel%"
goto finish

:dependency_failed
echo.
echo [NailongPet] 依赖安装失败，请检查网络连接后重试。
set "EXIT_CODE=1"
goto finish

:finish
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [NailongPet] 启动失败，退出码 %EXIT_CODE%。
    pause
)
exit /b %EXIT_CODE%
