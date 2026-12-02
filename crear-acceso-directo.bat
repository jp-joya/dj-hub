@echo off
rem Crea los accesos directos "DJ hub" (escritorio y menu Inicio): abre en su propia ventana, sin consola.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "instalador\instalar.ps1" -SoloAccesos -Destino "%CD%"
