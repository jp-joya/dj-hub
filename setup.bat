@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
echo === DJ hub: instalacion (solo la primera vez) ===
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo No encontre Python. Instala Python 3.11-3.13 desde python.org ^(marca "Add to PATH"^).
  pause & exit /b 1
)
%PY% --version
if not exist .venv\Scripts\python.exe (
  %PY% -m venv .venv
  if errorlevel 1 (echo No pude crear el entorno virtual & pause & exit /b 1)
)
set "VPY=.venv\Scripts\python.exe"
%VPY% -m pip install --upgrade pip
%VPY% -m pip install -r requirements.txt || (echo Fallo instalando dependencias & pause & exit /b 1)
%VPY% -m pip install -r requirements-analisis.txt || (echo Fallo instalando el analisis & pause & exit /b 1)
where yt-dlp >nul 2>nul || (echo Instalando yt-dlp & winget install -e --id yt-dlp.yt-dlp)
where ffmpeg >nul 2>nul || (echo Instalando ffmpeg & winget install -e --id Gyan.FFmpeg)
echo.
echo === Detectando hardware para elegir modelos ===
%VPY% -m djhub hardware --install
echo Listo. Abre DJ hub con djhub.bat
pause
