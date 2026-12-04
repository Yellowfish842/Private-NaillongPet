@echo off
chcp 65001 >nul
rem 启动统一奶龙入口：右键奶龙 -> 课表
setlocal
call "%~dp0..\launch.bat" --foreground %*
exit /b %errorlevel%
