@echo off
rem Compila el instalador DJhub-Setup.exe (necesita Inno Setup 6: winget install JRSoftware.InnoSetup)
rem la versión sale de djhub\__init__.py (__version__)
set "VER=1.0.0"
for /f %%v in ('powershell -NoProfile -Command "(Select-String -Path '%~dp0djhub\__init__.py' -Pattern '\d+\.\d+\.\d+').Matches[0].Value"') do set "VER=%%v"
cd /d "%~dp0instalador"
set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo Falta Inno Setup 6. Instalalo con:  winget install JRSoftware.InnoSetup
  pause & exit /b 1
)
"%ISCC%" /DAppVer=%VER% DJhub.iss || (pause & exit /b 1)
echo.
echo Listo: instalador\Output\DJhub-Setup.exe
pause
