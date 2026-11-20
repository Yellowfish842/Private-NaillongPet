@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo [NailongPet] Python 3 was not found.
exit /b 1
:use_py
py -3 launch.py %*
exit /b %errorlevel%
:use_python
python launch.py %*
exit /b %errorlevel%
