@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
if not exist .venv\Scripts\python.exe (
  echo Primero corre setup.bat
  pause & exit /b 1
)
.venv\Scripts\python.exe -m djhub --app %*
if errorlevel 1 pause
