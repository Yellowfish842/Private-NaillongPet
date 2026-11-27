@echo off
setlocal
call "%~dp0..\launch.bat" --foreground %*
exit /b %errorlevel%
