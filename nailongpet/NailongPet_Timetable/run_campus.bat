@echo off
chcp 65001 >nul
rem 从 i西湖 / 教务系统抓课表（命令行版）：先体检，再抓一次看看
rem 图形界面请用 run_panel.bat，然后在「导入」里选「从 i西湖抓取课表…」
setlocal
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONIOENCODING=utf-8"

echo ============================================
echo  1) 体检：命令在不在、能否连上登录页
echo ============================================
"%PY%" -m timetable.campus --check
echo.
echo ============================================
echo  2) 抓一次（自动挑方式；只在终端预览，不写库）
echo ============================================
"%PY%" -m timetable.campus
echo.
echo 说明：
echo   · 抓成功想直接写进课表，就加 --apply
echo   · 指定方式：--ics ^<地址^> / --from-html 课表.html / --web --login-url ^<登录页^> --user ^<学号^>
echo   · SIS / AMS 只在校园网或学校 VPN 内可达
echo.
pause
