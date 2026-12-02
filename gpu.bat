@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" (echo Primero corre setup.bat & pause & exit /b 1)
set "GPU="
for /f "usebackq delims=" %%G in (`powershell -NoProfile -Command "(Get-CimInstance Win32_VideoController).Name -join ' / '"`) do set "GPU=%%G"
echo Tarjeta de video detectada: !GPU!
echo.
echo !GPU! | findstr /i "nvidia" >nul && goto nvidia
echo !GPU! | findstr /i /c:" Arc" >nul && goto intel
goto directml

:nvidia
for %%I in (cu130 cu128 cu126) do (
  echo === Probando PyTorch con CUDA %%I ===
  "%VPY%" -m pip uninstall -y torch >nul 2>nul
  "%VPY%" -m pip install torch --index-url https://download.pytorch.org/whl/%%I
  "%VPY%" -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() else 1)" && goto ok
)
echo No logre activar CUDA. Actualiza el driver de NVIDIA y vuelve a correr gpu.bat.
"%VPY%" -m pip install torch
goto fin

:intel
echo === Probando PyTorch para Intel Arc (XPU) ===
"%VPY%" -m pip uninstall -y torch >nul 2>nul
"%VPY%" -m pip install torch --index-url https://download.pytorch.org/whl/xpu
"%VPY%" -c "import torch,sys; sys.exit(0 if torch.xpu.is_available() else 1)" && goto ok
echo No logre activar la Arc. Actualiza el driver de Intel y vuelve a correr gpu.bat.
"%VPY%" -m pip install torch
goto fin

:directml
echo === AMD / otra GPU: ONNX Runtime con DirectML ===
"%VPY%" -m pip uninstall -y onnxruntime >nul 2>nul
"%VPY%" -m pip install --upgrade onnxruntime-directml onnx onnxscript
"%VPY%" -c "import onnxruntime as o,sys; sys.exit(0 if 'DmlExecutionProvider' in o.get_available_providers() else 1)" || (
  echo No logre activar DirectML. Actualiza el driver de la GPU ^(AMD Adrenalin^) y vuelve a correr gpu.bat.
  echo Mientras tanto el genero corre en CPU.
  goto fin
)
echo.
echo GPU activada para genero via DirectML: !GPU!
echo La primera vez que analices se prepara el modelo para la GPU ^(~1-2 min^).
goto fin

:ok
echo.
"%VPY%" -c "import torch; d=torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'Intel XPU'; print('GPU activada para genero:', d)"

:fin
echo.
if /i not "%~1"=="nopause" pause
