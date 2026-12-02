# DJ hub: instalador para Windows 10/11 (no pide permisos de administrador).
# Descarga e instala todo lo necesario en una sola carpeta: Python, librerías, yt-dlp, ffmpeg
# y el modelo de género según tu tarjeta de video. Crea accesos directos en Inicio y en el escritorio.
#
#   instalar.ps1                      pregunta la carpeta y descarga la última versión de DJ hub
#   instalar.ps1 -Fuente <zip|carpeta> instala desde un .zip (URL o archivo) o una carpeta
#   instalar.ps1 -SoloEntorno         el código ya está en -Destino: solo prepara Python y herramientas
#   instalar.ps1 -SoloAccesos         solo crea los accesos directos
param([string]$Destino = "", [string]$Fuente = "", [switch]$SoloEntorno, [switch]$SoloAccesos, [switch]$SinAccesos, [switch]$SinPausa)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Host.UI.RawUI.WindowTitle = "Instalando DJ hub"

$UV_URL = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
$FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
$PY_VERSION = "3.12"

function Paso($n, $t) { Write-Host ""; Write-Host "[$n/6] $t" -ForegroundColor Green }
function Fin($msg, $code = 0) {
    Write-Host ""; Write-Host $msg -ForegroundColor $(if ($code) { "Red" } else { "Green" }); Write-Host ""
    if (-not $SinPausa) { Read-Host "Enter para cerrar" | Out-Null }
    exit $code
}
function Bajar($url, $out) {
    Write-Host "    Descargando $(Split-Path -Leaf $out)…"
    for ($i = 1; $i -le 3; $i++) {
        try { Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing; return } catch { if ($i -eq 3) { throw }; Start-Sleep -Seconds (3 * $i) }
    }
}
function Accesos($dir) {
    $py = Join-Path $dir ".venv\Scripts\pythonw.exe"
    $ico = Join-Path $dir "djhub\ui\static\images.ico"
    $sh = New-Object -ComObject WScript.Shell
    foreach ($place in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
        $lnk = $sh.CreateShortcut((Join-Path $place "DJ hub.lnk"))
        $lnk.TargetPath = $py
        $lnk.Arguments = "-X utf8 -m djhub --app --auto-cerrar"
        $lnk.WorkingDirectory = $dir
        if (Test-Path $ico) { $lnk.IconLocation = $ico }
        $lnk.Description = "DJ hub: descargar, analizar y catalogar música"
        $lnk.Save()
    }
    Write-Host "    Accesos directos «DJ hub» en el escritorio y en el menú Inicio."
}

try {
    # ---------------------------------------------------------------- carpeta
    if (-not $Destino) {
        if ($SoloEntorno -or $SoloAccesos) { $Destino = Split-Path -Parent $PSScriptRoot }
        else {
            Add-Type -AssemblyName System.Windows.Forms
            $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
            $dlg.Description = "¿Dónde instalo DJ hub? Se crea una carpeta «DJ hub» adentro (ocupa 2–5 GB con los modelos)."
            $dlg.SelectedPath = Join-Path $env:LOCALAPPDATA "Programs"
            if ($dlg.ShowDialog() -ne "OK") { Fin "Instalación cancelada." 1 }
            $Destino = Join-Path $dlg.SelectedPath "DJ hub"
        }
    }
    New-Item -ItemType Directory -Force -Path $Destino | Out-Null
    $Destino = (Resolve-Path $Destino).Path
    if ($SoloAccesos) { Accesos $Destino; Fin "Listo." }
    Write-Host "DJ hub se instala en: $Destino" -ForegroundColor Cyan
    $tmp = Join-Path $env:TEMP ("djhub-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null

    # ---------------------------------------------------------------- 1. código
    Paso 1 "Programa"
    if (-not $SoloEntorno) {
        if (-not $Fuente) { Fin "Falta -Fuente (el .zip de DJ hub). Usa el instalador DJhub-Setup.exe o pasa -Fuente <url o archivo .zip>." 1 }
        if (Test-Path $Fuente -PathType Container) { $src = $Fuente }
        else {
            $zip = Join-Path $tmp "djhub.zip"
            if ($Fuente -match '^https?://') { Bajar $Fuente $zip } else { Copy-Item $Fuente $zip }
            Expand-Archive $zip (Join-Path $tmp "src") -Force
            $src = Join-Path $tmp "src"
            $inner = Get-ChildItem $src -Directory | Where-Object { Test-Path (Join-Path $_.FullName "djhub") } | Select-Object -First 1
            if ($inner) { $src = $inner.FullName }
        }
        # no pisar tu configuración ni tus análisis si ya existían
        robocopy $src $Destino /E /NFL /NDL /NJH /NJS /NP /XD .git .venv data __pycache__ /XF config.json | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "No pude copiar los archivos (robocopy $LASTEXITCODE)" }
    }
    if (-not (Test-Path (Join-Path $Destino "djhub\__main__.py"))) { throw "No encuentro el programa en $Destino" }
    Write-Host "    OK"

    # ---------------------------------------------------------------- 2. uv (instala Python sin admin)
    Paso 2 "Python $PY_VERSION"
    $bin = Join-Path $Destino "bin"; New-Item -ItemType Directory -Force -Path $bin | Out-Null
    $uv = Join-Path $bin "uv.exe"
    if (-not (Test-Path $uv)) {
        Bajar $UV_URL (Join-Path $tmp "uv.zip")
        Expand-Archive (Join-Path $tmp "uv.zip") (Join-Path $tmp "uv") -Force
        Copy-Item (Get-ChildItem (Join-Path $tmp "uv") -Recurse -Filter uv.exe | Select-Object -First 1).FullName $uv
    }
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Destino "python"
    $env:UV_CACHE_DIR = Join-Path $Destino ".cache\uv"
    $venvPy = Join-Path $Destino ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) { & $uv venv (Join-Path $Destino ".venv") --python $PY_VERSION --seed --python-preference only-managed; if ($LASTEXITCODE) { throw "No pude crear el entorno de Python" } }

    # ---------------------------------------------------------------- 3. librerías
    Paso 3 "Librerías (la primera vez tarda unos minutos)"
    & $uv pip install --python $venvPy -r (Join-Path $Destino "requirements.txt") yt-dlp
    if ($LASTEXITCODE) { throw "Falló la instalación de librerías" }

    # ---------------------------------------------------------------- 4. ffmpeg
    Paso 4 "ffmpeg"
    if ((Test-Path (Join-Path $bin "ffprobe.exe")) -or ((Get-Command ffprobe -ErrorAction SilentlyContinue) -and (Get-Command ffmpeg -ErrorAction SilentlyContinue))) { Write-Host "    Ya está." }
    else {
        Bajar $FFMPEG_URL (Join-Path $tmp "ffmpeg.zip")
        Expand-Archive (Join-Path $tmp "ffmpeg.zip") (Join-Path $tmp "ffmpeg") -Force
        foreach ($exe in "ffmpeg.exe", "ffprobe.exe") { Copy-Item (Get-ChildItem (Join-Path $tmp "ffmpeg") -Recurse -Filter $exe | Select-Object -First 1).FullName $bin }
    }

    # ---------------------------------------------------------------- 5. modelos según el hardware
    Paso 5 "Modelos según tu PC (CPU, RAM y tarjeta de video)"
    $env:PYTHONUTF8 = "1"
    Push-Location $Destino
    & $venvPy -m djhub hardware --install
    Pop-Location
    if ($LASTEXITCODE) { Write-Host "    No pude instalar el modelo de género: DJ hub funciona igual y puedes reintentar desde setup.bat." -ForegroundColor Yellow }

    # ---------------------------------------------------------------- 6. accesos directos
    Paso 6 "Accesos directos"
    if (-not $SinAccesos) { Accesos $Destino } else { Write-Host "    (los crea el instalador)" }
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Fin "DJ hub quedó instalado. Ábrelo con el acceso directo «DJ hub»."
}
catch {
    Fin ("Algo falló: " + $_.Exception.Message + "`nVuelve a ejecutar el instalador: retoma desde donde quedó.") 1
}
