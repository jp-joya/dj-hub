# Instalador de un paquete de DJ hub. No necesita DJ hub ni Python.
#   instalar-virtualdj.bat  -> agrega las canciones con hot cues, energía y género a VirtualDJ
#   instalar-rekordbox.bat  -> crea rekordbox-listo.xml para importar en rekordbox
param([ValidateSet("virtualdj", "rekordbox")][string]$Programa = "virtualdj", [string]$BaseDatos = "", [switch]$SinPausa)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Fin($msg, $code = 0) { Write-Host ""; Write-Host $msg; Write-Host ""; if (-not $SinPausa) { Read-Host "Enter para cerrar" | Out-Null }; exit $code }

if (-not (Test-Path (Join-Path $here "Musica"))) { Fin "No encuentro la carpeta Musica. Descomprime el zip completo y ejecuta esto desde ahí." 1 }

if ($Programa -eq "rekordbox") {
    # file://localhost/D:/Mis%20Cosas/Paquete/Musica/...
    $parts = ($here -replace '\\', '/') -split '/' | ForEach-Object { [uri]::EscapeDataString($_) -replace '%3A', ':' }
    $url = $parts -join '/'
    $text = [IO.File]::ReadAllText((Join-Path $here "rekordbox.xml"), $utf8).Replace("__CARPETA__", $url)
    $out = Join-Path $here "rekordbox-listo.xml"
    [IO.File]::WriteAllText($out, $text, $utf8)
    Fin ("Listo: $out`n`nEn rekordbox:`n 1. Preferencias > Avanzado > Base de datos > 'rekordbox xml': elige rekordbox-listo.xml`n" +
         " 2. Preferencias > Vista > Diseño: marca 'rekordbox xml'`n 3. En la barra lateral abre 'rekordbox xml' > 'DJ hub'`n" +
         " 4. Clic derecho en cada lista > Importar lista de reproducción`n" +
         "Si las canciones ya estaban en tu colección, quítalas de ahí antes: si no, entran sin hot cues ni energía.`n" +
         "Se importan BPM, grid, hot cues con nombre (A-H), género y energía (en Comentarios y Agrupación).")
}

# ---------------------------------------------------------------- VirtualDJ
if (Get-Process | Where-Object { $_.ProcessName -like "virtualdj*" }) { Fin "Cierra VirtualDJ y vuelve a ejecutar este instalador." 1 }
# VirtualDJ guarda las canciones de cada disco en <disco>\VirtualDJ\database.xml, y las del disco del sistema en Documentos
$drive = [IO.Path]::GetPathRoot($here)
$home_db = @("$env:USERPROFILE\Documents\VirtualDJ\database.xml", "$env:USERPROFILE\OneDrive\Documents\VirtualDJ\database.xml",
             "$env:LOCALAPPDATA\VirtualDJ\database.xml") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($drive -ieq "$env:SystemDrive\") { $db = $home_db } else { $db = Join-Path $drive "VirtualDJ\database.xml" }
if ($BaseDatos) { $db = $BaseDatos }
if (-not $db) { $db = Read-Host "No encontré la base de datos de VirtualDJ. Pega la ruta de database.xml" }
if (-not (Test-Path $db)) {
    if (-not $home_db) { Fin "No encontré VirtualDJ en este PC. Ábrelo una vez y vuelve a intentar." 1 }
    New-Item -ItemType Directory -Force (Split-Path $db) | Out-Null
    [IO.File]::WriteAllText($db, "<?xml version=`"1.0`" encoding=`"UTF-8`"?>`r`n<VirtualDJ_Database Version=`"2026`">`r`n</VirtualDJ_Database>`r`n", $utf8)
}
$esc = [Security.SecurityElement]::Escape($here)
$frag = New-Object Xml.XmlDocument
$frag.LoadXml([IO.File]::ReadAllText((Join-Path $here "virtualdj.xml"), $utf8).Replace("__CARPETA__", $esc))
$doc = New-Object Xml.XmlDocument
$doc.PreserveWhitespace = $false
$doc.Load($db)
$backup = "$db.antes-de-djhub-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".xml"
Copy-Item $db $backup
$n = 0
foreach ($song in $frag.DocumentElement.SelectNodes("Song")) {
    $path = $song.GetAttribute("FilePath")
    foreach ($old in @($doc.DocumentElement.SelectNodes("Song") | Where-Object { $_.GetAttribute("FilePath") -ieq $path })) {
        [void]$doc.DocumentElement.RemoveChild($old)
    }
    [void]$doc.DocumentElement.AppendChild($doc.ImportNode($song, $true))
    $n++
}
$set = New-Object Xml.XmlWriterSettings
$set.Encoding = $utf8; $set.Indent = $true; $set.IndentChars = " "; $set.NewLineChars = "`r`n"
$w = [Xml.XmlWriter]::Create($db, $set); $doc.Save($w); $w.Close()
Fin "Listo: $n canciones agregadas a VirtualDJ ($db).`nCopia de seguridad: $backup`nÁbrelo: User 1 = subgénero, User 2 = energía, hot cues en los pads 1-8.`nNo muevas la carpeta Musica (si la mueves, vuelve a ejecutar este instalador)."
