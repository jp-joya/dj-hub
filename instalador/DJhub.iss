; Instalador de DJ hub (Inno Setup 6). Compílalo con crear-instalador.bat -> instalador\Output\DJhub-Setup.exe
; Copia el programa a la carpeta que elijas y luego instalar.ps1 descarga Python, librerías, ffmpeg y modelos.
#ifndef AppVer
  #define AppVer "1.0.0"
#endif

[Setup]
AppId={{6C1F3B0E-5D0A-4E7B-9C61-4D4A48554201}
AppName=DJ hub
AppVersion={#AppVer}
AppPublisher=DJ hub
DefaultDirName={localappdata}\Programs\DJ hub
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=DJhub-Setup
SetupIconFile=..\djhub\ui\static\images.ico
UninstallDisplayIcon={app}\djhub\ui\static\images.ico
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el escritorio"

[Files]
Source: "..\djhub\*"; DestDir: "{app}\djhub"; Flags: recursesubdirs ignoreversion; Excludes: "__pycache__\*,*.pyc"
Source: "..\config\config.example.json"; DestDir: "{app}\config"; Flags: ignoreversion
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\djhub.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\setup.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\design-system\*"; DestDir: "{app}\design-system"; Flags: recursesubdirs ignoreversion
Source: "instalar.ps1"; DestDir: "{app}\instalador"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\DJ hub"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-X utf8 -m djhub --app --auto-cerrar"; WorkingDir: "{app}"; IconFilename: "{app}\djhub\ui\static\images.ico"; AppUserModelID: "DJhub.App"
Name: "{autodesktop}\DJ hub"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-X utf8 -m djhub --app --auto-cerrar"; WorkingDir: "{app}"; IconFilename: "{app}\djhub\ui\static\images.ico"; AppUserModelID: "DJhub.App"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\instalador\instalar.ps1"" -SoloEntorno -SinAccesos -SinPausa -Destino ""{app}"""; StatusMsg: "Descargando Python, librerías, ffmpeg y modelos (5 a 15 minutos)…"; Flags: waituntilterminated
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-X utf8 -m djhub --app --auto-cerrar"; WorkingDir: "{app}"; Description: "Abrir DJ hub"; Flags: postinstall nowait skipifsilent
; tras una actualización silenciosa desde la app (Instalar y reiniciar): vuelve a abrir DJ hub
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-X utf8 -m djhub --app --auto-cerrar"; WorkingDir: "{app}"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
; solo lo que instaló DJ hub; tu música y tu configuración no se tocan
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\.cache"
Type: filesandordirs; Name: "{app}\djhub"
