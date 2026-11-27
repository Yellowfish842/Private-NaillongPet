@echo off
rem 把课表文件拖到这个 bat 上：用 AI 认出课表，先打印结果（不写库）
rem 想直接写进课表库，就在命令行加 --apply：
rem   python -m timetable.aiimport "我的课表.pdf" --apply
setlocal
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"
if "%~1"=="" (
  echo 用法：把课表文件（PDF / Word / Excel）拖到 run_ai_import.bat 上
  pause
  exit /b 1
)
"%PY%" -m timetable.aiimport "%~1" %2 %3 %4
pause
