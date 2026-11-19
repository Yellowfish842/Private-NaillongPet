@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if not errorlevel 1 (
    set "PY=py -3"
    goto :run
)

where python >nul 2>nul
if not errorlevel 1 (
    set "PY=python"
    goto :run
)

echo [NailongPet] Python 3 was not found.
echo Install it from https://www.python.org/downloads/ and tick "Add Python to PATH".
pause
exit /b 1

:run
%PY% "%~dp0launch.py" %*
if errorlevel 1 pause
exit /b %errorlevel%
