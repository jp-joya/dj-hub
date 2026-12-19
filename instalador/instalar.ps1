# DJ hub: instalador para Windows 10/11 (no pide permisos de administrador).
# Descarga e instala todo lo necesario en una sola carpeta. Siempre (base): Python, librerías base, yt-dlp,
# ffmpeg, WebView2 y accesos directos. Opcionales, según -Componentes:
#   analisis   analizar canciones nuevas (librosa y soundfile, requirements-analisis.txt; ~290 MB)
#   genero     detectar género: el modelo según tu tarjeta de video (hardware --install; ~1 GB); implica analisis
# Los pasos de los opcionales que no se piden se omiten (se pueden instalar después desde la app).
#
#   instalar.ps1                      pregunta la carpeta y descarga la última versión de DJ hub
#   instalar.ps1 -Fuente <zip|carpeta> instala desde un .zip (URL o archivo) o una carpeta
#   instalar.ps1 -SoloEntorno         el código ya está en -Destino: solo prepara Python y herramientas
#   instalar.ps1 -SoloAccesos         solo crea los accesos directos
#   instalar.ps1 -Componentes analisis,genero   lista de opcionales separada por comas ("" = solo la base).
#                                     Sin el parámetro se instala todo (uso manual por consola).
param([string]$Destino = "", [string]$Fuente = "", [string]$Componentes = "", [switch]$SoloEntorno, [switch]$SoloAccesos, [switch]$SinAccesos, [switch]$SinPausa)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Host.UI.RawUI.WindowTitle = "Instalando DJ hub"
# sin consola (el instalador de Inno lee la salida para mostrar el progreso): UTF-8 para que lleguen bien las tildes
if ([Console]::IsOutputRedirected) { try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { } }

$UV_URL = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
# ffmpeg: GitHub (BtbN, build "shared" de ~90 MB, más rápido) y, si falla, gyan.dev (~115 MB, a veces lento)
$FFMPEG_URLS = @("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl-shared.zip",
                 "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip")
$PY_VERSION = "3.12"
# componentes opcionales: sin -Componentes = todo
$lista = @()
if ($PSBoundParameters.ContainsKey("Componentes")) { $lista = @($Componentes -split '[,;\s]+' | Where-Object { $_ } | ForEach-Object { $_.ToLowerInvariant() }) }
$todo = -not $PSBoundParameters.ContainsKey("Componentes")
$conGenero = $todo -or ($lista -contains "genero")
$conAnalisis = $conGenero -or ($lista -contains "analisis")

function Paso($n, $t) { Write-Host ""; Write-Host "[$n/6] $t" -ForegroundColor Green }
function Fin($msg, $code = 0) {
    Write-Host ""; Write-Host $msg -ForegroundColor $(if ($code) { "Red" } else { "Green" }); Write-Host ""
    try { Stop-Transcript | Out-Null } catch { }
    if (-not $SinPausa) { Read-Host "Enter para cerrar" | Out-Null }
    exit $code
}
# Ejecuta un programa nativo (uv, python…) y muestra su salida, también stderr, sin que
# $ErrorActionPreference = "Stop" lo convierta en excepción (en PS 5.1 pasa al redirigir 2>&1).
# Devuelve el código de salida; la salida queda en la pantalla y en el log.
function Nativo($exe, [string[]]$argumentos) {
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $exe @argumentos 2>&1 | ForEach-Object { Write-Host ("    " + "$_") } }
    finally { $ErrorActionPreference = $old }
    return $LASTEXITCODE
}
function TieneRaros($t) { return ($t -match '[^\x20-\x7E]') }
function MB($b) { return ("{0:N1}" -f ($b / 1MB)) }
# Descarga probando cada URL en orden. Con curl.exe (Windows 10 1803+): corta si la velocidad se queda
# por debajo de ~50 KB/s durante 30 s y reintenta; muestra el avance cada 2 s (lo ve el asistente de Inno).
function Bajar([string[]]$urls, $out) {
    $nombre = Split-Path -Leaf $out
    $curl = (Get-Command curl.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    foreach ($url in $urls) {
        $servidor = ([uri]$url).Host
        for ($i = 1; $i -le 2; $i++) {
            Write-Host "    Descargando $nombre desde $servidor…"
            Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue
            $t0 = Get-Date
            try {
                if ($curl) {
                    $total = 0
                    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
                    $cab = & $curl -sIL --max-time 20 $url 2>$null
                    $ErrorActionPreference = $old
                    $l = $cab | Where-Object { $_ -match '^content-length:\s*\d+' } | Select-Object -Last 1
                    if ($l -match '(\d+)') { $total = [int64]$Matches[1] }
                    $err = "$out.curl.txt"
                    $argumentos = "-L --fail -sS --retry 3 --retry-delay 3 --connect-timeout 20 --speed-limit 50000 --speed-time 30 -o `"$out`" `"$url`""
                    $p = Start-Process -FilePath $curl -ArgumentList $argumentos -NoNewWindow -PassThru -RedirectStandardError $err
                    $null = $p.Handle   # sin esto ExitCode puede quedar vacío
                    $prox = 2
                    while (-not $p.HasExited) {
                        Start-Sleep -Milliseconds 250
                        $seg = ((Get-Date) - $t0).TotalSeconds
                        if ($seg -ge $prox) {
                            $prox = $seg + 2
                            $b = 0; if (Test-Path -LiteralPath $out) { $b = (Get-Item -LiteralPath $out).Length }
                            $vel = "{0:N1} MB/s" -f ($b / 1MB / [Math]::Max($seg, 1))
                            if ($total -gt 0) { Write-Host ("    {0}: {1} de {2} MB ({3}%) · {4}" -f $nombre, (MB $b), (MB $total), [int](100 * $b / $total), $vel) }
                            else { Write-Host ("    {0}: {1} MB · {2}" -f $nombre, (MB $b), $vel) }
                        }
                    }
                    $p.WaitForExit()
                    $msg = ""; if (Test-Path -LiteralPath $err) { $msg = (Get-Content -LiteralPath $err -Raw); Remove-Item -LiteralPath $err -Force -ErrorAction SilentlyContinue }
                    if ($p.ExitCode -ne 0) { throw "curl código $($p.ExitCode): $("$msg".Trim())" }
                }
                else {
                    Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing -TimeoutSec 900
                }
                if (-not (Test-Path -LiteralPath $out) -or (Get-Item -LiteralPath $out).Length -eq 0) { throw "el archivo quedó vacío" }
                Write-Host ("    {0} OK ({1} MB en {2:N0} s)" -f $nombre, (MB (Get-Item -LiteralPath $out).Length), ((Get-Date) - $t0).TotalSeconds)
                return
            }
            catch {
                Write-Host "    Falló la descarga desde ${servidor}: $($_.Exception.Message)" -ForegroundColor Yellow
                Start-Sleep -Seconds 3
            }
        }
    }
    throw "No pude descargar $nombre (revisa tu conexión)"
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
        if (Test-Path -LiteralPath $ico) { $lnk.IconLocation = $ico }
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
            $dlg.Description = "¿Dónde instalo DJ hub? Se crea una carpeta «DJ hub» adentro (ocupa unos 700 MB; hasta 2–5 GB con los modelos)."
            $dlg.SelectedPath = Join-Path $env:LOCALAPPDATA "Programs"
            if ($dlg.ShowDialog() -ne "OK") { Fin "Instalación cancelada." 1 }
            $Destino = Join-Path $dlg.SelectedPath "DJ hub"
        }
    }
    New-Item -ItemType Directory -Force -Path $Destino | Out-Null
    $Destino = (Resolve-Path -LiteralPath $Destino).Path
    # log de todo lo que pasa (el instalador de Inno no muestra esta ventana ni el código de salida)
    New-Item -ItemType Directory -Force -Path (Join-Path $Destino "instalador") | Out-Null
    try { Start-Transcript -Path (Join-Path $Destino "instalador\instalar.log") -Append -Force | Out-Null } catch { }
    Write-Host ("PowerShell " + $PSVersionTable.PSVersion + " | " + [Environment]::OSVersion.VersionString + " | " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
    Write-Host "Destino: $Destino"
    Write-Host "TEMP: $env:TEMP"
    Write-Host ("Destino con espacios: " + ($Destino -match ' ') + " | con caracteres no ASCII: " + (TieneRaros $Destino))
    Write-Host ("TEMP con espacios: " + ($env:TEMP -match ' ') + " | con caracteres no ASCII: " + (TieneRaros $env:TEMP))
    if ($SoloAccesos) { Accesos $Destino; Fin "Listo." }
    Write-Host "DJ hub se instala en: $Destino" -ForegroundColor Cyan
    Write-Host ("Componentes: base" + $(if ($conAnalisis) { ", analisis" }) + $(if ($conGenero) { ", genero" }))
    $tmp = Join-Path $env:TEMP ("djhub-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null

    # ---------------------------------------------------------------- 1. código
    Paso 1 "Programa"
    if (-not $SoloEntorno) {
        if (-not $Fuente) { Fin "Falta -Fuente (el .zip de DJ hub). Usa el instalador DJhub-Setup.exe o pasa -Fuente <url o archivo .zip>." 1 }
        if (Test-Path -LiteralPath $Fuente -PathType Container) { $src = $Fuente }
        else {
            $zip = Join-Path $tmp "djhub.zip"
            if ($Fuente -match '^https?://') { Bajar $Fuente $zip } else { Copy-Item -LiteralPath $Fuente $zip }
            Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $tmp "src") -Force
            $src = Join-Path $tmp "src"
            $inner = Get-ChildItem -LiteralPath $src -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName "djhub") } | Select-Object -First 1
            if ($inner) { $src = $inner.FullName }
        }
        # no pisar tu configuración ni tus análisis si ya existían
        robocopy "$src" "$Destino" /E /NFL /NDL /NJH /NJS /NP /XD .git .venv data __pycache__ /XF config.json | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "No pude copiar los archivos (robocopy $LASTEXITCODE)" }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Destino "djhub\__main__.py"))) { throw "No encuentro el programa en $Destino" }
    Write-Host "    OK"

    # ---------------------------------------------------------------- 2. uv (instala Python sin admin)
    Paso 2 "Python $PY_VERSION"
    $bin = Join-Path $Destino "bin"; New-Item -ItemType Directory -Force -Path $bin | Out-Null
    $uv = Join-Path $bin "uv.exe"
    if (-not (Test-Path -LiteralPath $uv)) {
        Bajar $UV_URL (Join-Path $tmp "uv.zip")
        Expand-Archive -LiteralPath (Join-Path $tmp "uv.zip") -DestinationPath (Join-Path $tmp "uv") -Force
        Copy-Item -LiteralPath (Get-ChildItem -LiteralPath (Join-Path $tmp "uv") -Recurse -Filter uv.exe | Select-Object -First 1).FullName -Destination $uv
    }
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Destino "python"
    $env:UV_CACHE_DIR = Join-Path $Destino ".cache\uv"
    $venvDir = Join-Path $Destino ".venv"
    $venvPy = Join-Path $venvDir "Scripts\python.exe"
    # uv deja un enlace (junction) "cpython-3.12-…" hacia "cpython-3.12.N-…". Los procesos que lanza el
    # instalador de Inno heredan su protección contra enlaces y no pueden atravesarlo (os error 448),
    # así que el entorno debe apuntar a la carpeta con la versión exacta, nunca al enlace.
    $cfg = Join-Path $venvDir "pyvenv.cfg"
    if ((Test-Path -LiteralPath $cfg) -and ((Get-Content -LiteralPath $cfg -Encoding UTF8) -match '^home\s*=.*cpython-\d+\.\d+-')) {
        Write-Host "    El entorno anterior apunta al enlace de Python: lo vuelvo a crear."
        Remove-Item -LiteralPath $venvDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    if (-not (Test-Path -LiteralPath $venvPy)) {
        if (Test-Path -LiteralPath $venvDir) { Remove-Item -LiteralPath $venvDir -Recurse -Force -ErrorAction SilentlyContinue }  # restos de un intento anterior
        $rc = Nativo $uv @("python", "install", $PY_VERSION, "--no-bin", "--no-registry")  # nada fuera de la carpeta de DJ hub
        if ($rc) { throw "No pude descargar Python $PY_VERSION (uv python install, código $rc)" }
        $pyDir = Get-ChildItem -LiteralPath $env:UV_PYTHON_INSTALL_DIR -Directory |
            Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -and $_.Name -match ('^cpython-' + [regex]::Escape($PY_VERSION) + '\.(\d+)-windows') } |
            Sort-Object { [int](($_.Name -split '[-.]')[3]) } | Select-Object -Last 1
        if (-not $pyDir) { throw "No encuentro Python $PY_VERSION en $env:UV_PYTHON_INSTALL_DIR" }
        $pyExacto = ($pyDir.Name -split '-')[1]   # p. ej. 3.12.16
        Write-Host "    Python $pyExacto"
        $rc = Nativo $uv @("venv", $venvDir, "--python", $pyExacto, "--seed", "--python-preference", "only-managed")
        if ($rc) { throw "No pude crear el entorno de Python (uv venv, código $rc)" }
    }

    # ---------------------------------------------------------------- 3. librerías
    Paso 3 "Librerías (la primera vez tarda unos minutos)"
    $rc = Nativo $uv @("pip", "install", "--python", $venvPy, "-r", (Join-Path $Destino "requirements.txt"), "yt-dlp")
    if ($rc) { throw "Falló la instalación de librerías (uv pip, código $rc)" }
    # el entorno tiene que haber quedado completo (el instalador de Inno abre pythonw.exe al terminar)
    foreach ($f in "python.exe", "pythonw.exe") {
        $ruta = Join-Path $Destino ".venv\Scripts\$f"
        if (-not (Test-Path -LiteralPath $ruta)) { throw "Falta ${ruta}: el entorno de Python no quedó creado." }
    }
    Write-Host "    Entorno de Python OK."
    if ($conAnalisis) {
        $reqAn = Join-Path $Destino "requirements-analisis.txt"
        if (-not (Test-Path -LiteralPath $reqAn)) { throw "Falta requirements-analisis.txt en $Destino" }
        Write-Host "    Librerías para analizar canciones…"
        $rc = Nativo $uv @("pip", "install", "--python", $venvPy, "-r", $reqAn)
        if ($rc) { throw "Falló la instalación de las librerías de análisis (uv pip, código $rc)" }
    }
    else { Write-Host "    Análisis de canciones: no se instala (puedes añadirlo después desde DJ hub)." }

    # WebView2: el motor de la ventana de DJ hub. Windows 11 y casi todos los Windows 10 ya lo traen; si falta se instala el oficial (sin pasos para el usuario)
    $wv2 = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    $wv2Ok = $false
    foreach ($clave in "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$wv2", "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$wv2", "HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$wv2") {
        $pv = (Get-ItemProperty -LiteralPath $clave -Name pv -ErrorAction SilentlyContinue).pv
        if ($pv -and $pv -ne "0.0.0.0") { $wv2Ok = $true; Write-Host "    WebView2 $pv OK."; break }
    }
    if (-not $wv2Ok) {
        try {
            $wv2Exe = Join-Path $tmp "MicrosoftEdgeWebview2Setup.exe"
            Bajar @("https://go.microsoft.com/fwlink/p/?LinkId=2124703") $wv2Exe
            Write-Host "    Instalando WebView2…"
            $p = Start-Process -FilePath $wv2Exe -ArgumentList "/silent /install" -PassThru -Wait
            Write-Host "    WebView2: código de salida $($p.ExitCode)."
        }
        catch { Write-Host "    No pude instalar WebView2: $($_.Exception.Message). DJ hub se abrirá en el navegador." -ForegroundColor Yellow }
    }

    # ---------------------------------------------------------------- 4. ffmpeg
    Paso 4 "ffmpeg"
    if ((Test-Path -LiteralPath (Join-Path $bin "ffprobe.exe")) -or ((Get-Command ffprobe -ErrorAction SilentlyContinue) -and (Get-Command ffmpeg -ErrorAction SilentlyContinue))) { Write-Host "    Ya está." }
    else {
        Bajar $FFMPEG_URLS (Join-Path $tmp "ffmpeg.zip")
        Write-Host "    Descomprimiendo ffmpeg…"
        Expand-Archive -LiteralPath (Join-Path $tmp "ffmpeg.zip") -DestinationPath (Join-Path $tmp "ffmpeg") -Force
        $ffmpegExe = Get-ChildItem -LiteralPath (Join-Path $tmp "ffmpeg") -Recurse -Filter ffmpeg.exe | Select-Object -First 1
        if (-not $ffmpegExe -or -not (Test-Path -LiteralPath (Join-Path $ffmpegExe.DirectoryName "ffprobe.exe"))) { throw "El .zip de ffmpeg no trae ffmpeg.exe y ffprobe.exe" }
        # la build "shared" trae DLLs junto a los .exe: se copian todos a bin
        Get-ChildItem -LiteralPath $ffmpegExe.DirectoryName -File | Where-Object { $_.Name -in "ffmpeg.exe", "ffprobe.exe" -or $_.Extension -eq ".dll" } |
            ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $bin -Force }
        $version = & (Join-Path $bin "ffprobe.exe") -version
        if ($LASTEXITCODE) { throw "ffprobe no arranca (código $LASTEXITCODE)" }
        Write-Host ("    " + ($version | Select-Object -First 1))
    }

    # ---------------------------------------------------------------- 5. modelos según el hardware
    if ($conGenero) { Paso 5 "Modelos según tu PC (CPU, RAM y tarjeta de video)" }
    else { Paso 5 "Modelos (omitido: puedes añadirlos después desde DJ hub)" }
    $rc = 0
    if ($conGenero) {
        $env:PYTHONUTF8 = "1"
        Push-Location $Destino
        $rc = Nativo $venvPy @("-m", "djhub", "hardware", "--install")
        Pop-Location
    }
    if ($rc) { Write-Host "    No pude instalar el modelo de género: DJ hub funciona igual y puedes reintentar desde setup.bat." -ForegroundColor Yellow }

    # ---------------------------------------------------------------- 6. accesos directos
    Paso 6 "Accesos directos"
    if (-not $SinAccesos) { Accesos $Destino } else { Write-Host "    (los crea el instalador)" }
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Fin "DJ hub quedó instalado. Ábrelo con el acceso directo «DJ hub»."
}
catch {
    Fin ("Algo falló: " + $_.Exception.Message + "`nVuelve a ejecutar el instalador: retoma desde donde quedó.") 1
}
