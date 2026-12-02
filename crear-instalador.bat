@echo off
rem Compila el instalador DJhub-Setup.exe (necesita Inno Setup 6: winget install JRSoftware.InnoSetup)
rem la versión sale de djhub\__init__.py (__version__)
set "VER=1.0.0"
for /f %%v in ('powershell -NoProfile -Command "(Select-String -Path '%~dp0djhub\__init__.py' -Pattern '\d+\.\d+\.\d+').Matches[0].Value"') do set "VER=%%v"
cd /d "%~dp0instalador"
rem lanzador DJhub.exe (C#, con el csc.exe de .NET Framework que trae Windows)
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
> launcher\Version.g.cs echo namespace DJhubLauncher { static class Version { public const string Value = "%VER%.0"; } }
"%CSC%" /nologo /target:winexe /optimize+ /win32icon:..\djhub\ui\static\images.ico /out:launcher\DJhub.exe launcher\DJhub.cs launcher\Version.g.cs || (echo No pude compilar el lanzador & pause & exit /b 1)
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
