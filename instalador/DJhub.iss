; Instalador de DJ hub (Inno Setup 6). Compílalo con crear-instalador.bat -> instalador\Output\DJhub-Setup.exe
; Copia el programa a la carpeta que elijas y luego instalar.ps1 descarga Python, librerías y ffmpeg, y
; lo que marques en los componentes (análisis de canciones y modelo de género).
#ifndef AppVer
  #define AppVer "1.0.0"
#endif
#define UninstKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\{6C1F3B0E-5D0A-4E7B-9C61-4D4A48554201}_is1"

[Setup]
AppId={{6C1F3B0E-5D0A-4E7B-9C61-4D4A48554201}
AppName=DJ hub
AppVersion={#AppVer}
AppPublisher=DJ hub
DefaultDirName={localappdata}\Programs\DJ hub
DisableProgramGroupPage=yes
; siempre como administrador (UAC). Carpeta a elegir (por defecto AppData del usuario; [Dirs] da permiso a los
; usuarios), accesos en su menú Inicio y escritorio, y la app se abre sin elevar (runasoriginaluser).
PrivilegesRequired=admin
UsedUserAreasWarning=no
; Inno 6.7 activa RedirectionGuard por defecto y lo heredan los procesos hijos: uv no puede crear ni
; atravesar sus enlaces (junction) de Python (os error 448) y el entorno no se crea.
RedirectionGuard=no
OutputDir=Output
OutputBaseFilename=DJhub-Setup
SetupIconFile=..\djhub\ui\static\images.ico
UninstallDisplayIcon={app}\DJhub.exe
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Types]
Name: "solo"; Description: "Solo Sharing y biblioteca (rápido)"
Name: "full"; Description: "Completa (analizar canciones y detectar género)"
Name: "custom"; Description: "Personalizada"; Flags: iscustom

[Components]
Name: "base"; Description: "DJ hub, Sharing y biblioteca (Python, ffmpeg y yt-dlp)"; Types: solo full custom; Flags: fixed
Name: "analisis"; Description: "Analizar canciones nuevas (~290 MB)"; Types: full custom; ExtraDiskSpaceRequired: 304087040
Name: "genero"; Description: "Detectar género (~1 GB)"; Types: full custom; ExtraDiskSpaceRequired: 1073741824

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el escritorio"

[Files]
Source: "..\djhub\*"; DestDir: "{app}\djhub"; Flags: recursesubdirs ignoreversion; Excludes: "__pycache__\*,*.pyc"
Source: "..\config\config.example.json"; DestDir: "{app}\config"; Flags: ignoreversion
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\requirements-analisis.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\djhub.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\setup.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\design-system\*"; DestDir: "{app}\design-system"; Flags: recursesubdirs ignoreversion
Source: "instalar.ps1"; DestDir: "{app}\instalador"; Flags: ignoreversion
; lanzador (lo compila crear-instalador.bat): abre .venv\Scripts\pythonw.exe -m djhub --app
Source: "launcher\DJhub.exe"; DestDir: "{app}"; Flags: ignoreversion

[Dirs]
; la app escribe data\, config\ y .venv dentro de su carpeta y se abre sin elevar: los usuarios necesitan
; poder modificarla aunque esté en Program Files u otro disco (se hereda a todo lo que se cree dentro)
Name: "{app}"; Permissions: users-modify

[Icons]
Name: "{userprograms}\DJ hub"; Filename: "{app}\DJhub.exe"; WorkingDir: "{app}"; AppUserModelID: "DJhub.App"
Name: "{userdesktop}\DJ hub"; Filename: "{app}\DJhub.exe"; WorkingDir: "{app}"; AppUserModelID: "DJhub.App"; Tasks: desktopicon

[Run]
Filename: "{app}\DJhub.exe"; WorkingDir: "{app}"; Description: "Abrir DJ hub"; Flags: postinstall nowait skipifsilent runasoriginaluser; Check: SetupOk
; tras una actualización silenciosa desde la app (Instalar y reiniciar): vuelve a abrir DJ hub
Filename: "{app}\DJhub.exe"; WorkingDir: "{app}"; Flags: nowait runasoriginaluser; Check: SetupOk and WizardSilent

[UninstallDelete]
; solo lo que instaló DJ hub; tu música y tu configuración no se tocan
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\.cache"
Type: filesandordirs; Name: "{app}\djhub"

[Code]
var
  EntornoOk: Boolean;
  Paso: Integer;

function SetupOk: Boolean;
begin
  Result := EntornoOk;
end;

{ ¿Ya hay un entorno de DJ hub en la carpeta elegida? Entonces es una actualización o reinstalación. }
function EsActualizacion: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\.venv\Scripts\python.exe'));
end;

{ Lo que ya estaba instalado (también lo que la app añadió después): no se vuelve a bajar lo que no estaba. }
function ComponentesActuales: String;
var
  Sp: String;
begin
  Result := '';
  Sp := ExpandConstant('{app}\.venv\Lib\site-packages\');
  if DirExists(Sp + 'librosa') then Result := 'analisis';
  if DirExists(Sp + 'torch') or DirExists(Sp + 'onnxruntime') or FileExists(ExpandConstant('{app}\data\maest.onnx')) then
  begin
    if Result = '' then Result := 'analisis';
    Result := Result + ',genero';
  end;
end;

function ComponentesElegidos: String;
begin
  if EsActualizacion then Result := ComponentesActuales
  else
  begin
    Result := '';
    if WizardIsComponentSelected('analisis') then Result := 'analisis';
    if WizardIsComponentSelected('genero') then
    begin
      if Result = '' then Result := 'analisis';
      Result := Result + ',genero';
    end;
  end;
end;

{ La página de componentes solo sale en una instalación nueva }
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if PageID = wpSelectComponents then
    Result := FileExists(WizardDirValue + '\.venv\Scripts\python.exe');
end;

{ «Detectar género» necesita «Analizar canciones»: marcar una marca la otra; desmarcar el análisis desmarca el género.
  Los ítems de la lista van en el orden de [Components]: 0 base, 1 analisis, 2 genero. }
procedure ComponentesClickCheck(Sender: TObject);
begin
  with WizardForm.ComponentsList do
  begin
    if (ItemIndex = 2) and Checked[2] then Checked[1] := True;
    if (ItemIndex = 1) and (not Checked[1]) then Checked[2] := False;
  end;
  WizardForm.ComponentsList.Invalidate;
end;

procedure InitializeWizard;
begin
  WizardForm.ComponentsList.OnClickCheck := @ComponentesClickCheck;
end;

{ Recibe cada línea que imprime instalar.ps1 (sin ventana de consola) y la muestra en el asistente:
  "[3/6] Librerías…" cambia el título y la barra; el resto va como detalle debajo. }
procedure OnPsLog(const S: String; const Error, FirstLine: Boolean);
var
  T: String;
  N: Integer;
begin
  Log('instalar.ps1: ' + S);
  T := Trim(S);
  if T = '' then Exit;
  if (Length(T) >= 6) and (T[1] = '[') and (T[3] = '/') and (T[5] = ']') then
  begin
    N := StrToIntDef(Copy(T, 2, 1), 0);
    if (N >= 1) and (N <= 6) then
    begin
      Paso := N;
      WizardForm.StatusLabel.Caption := Format('Paso %d de 6: %s', [N, Trim(Copy(T, 6, MaxInt))]);
      WizardForm.ProgressGauge.Position := (N - 1) * 100;
      WizardForm.FilenameLabel.Caption := '';
    end;
  end
  else
  begin
    if Length(T) > 110 then T := Copy(T, 1, 107) + '...';
    WizardForm.FilenameLabel.Caption := T;
    { avanza un poco dentro del paso para que se note que sigue trabajando }
    if (Paso >= 1) and (WizardForm.ProgressGauge.Position < Paso * 100 - 5) then
      WizardForm.ProgressGauge.Position := WizardForm.ProgressGauge.Position + 1;
  end;
  WizardForm.StatusLabel.Update;
  WizardForm.FilenameLabel.Update;
  WizardForm.ProgressGauge.Update;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Params, Comps, CompTxt: String;
begin
  { hasta la 1.1.0 se instalaba sin admin y el desinstalador quedaba en HKCU; ahora queda en HKLM:
    se borra la entrada vieja para que «DJ hub» no salga dos veces en Aplicaciones }
  if (CurStep = ssDone) and RegKeyExists(HKLM, '{#UninstKey}') and RegKeyExists(HKCU, '{#UninstKey}') then
    RegDeleteKeyIncludingSubkeys(HKCU, '{#UninstKey}');
  if CurStep = ssPostInstall then
  begin
    EntornoOk := False;
    Paso := 0;
    Comps := ComponentesElegidos;
    if Comps = '' then CompTxt := ' (1 a 3 minutos)'
    else if Pos('genero', Comps) > 0 then CompTxt := ', análisis y modelos (5 a 15 minutos)'
    else CompTxt := ' y análisis (3 a 6 minutos)';
    WizardForm.StatusLabel.Caption := 'Descargando Python, librerías y ffmpeg' + CompTxt + '…';
    WizardForm.FilenameLabel.Caption := '';
    WizardForm.ProgressGauge.Min := 0;
    WizardForm.ProgressGauge.Max := 600;
    WizardForm.ProgressGauge.Position := 0;
    WizardForm.Refresh;
    Params := '-NoProfile -ExecutionPolicy Bypass -File ' +
      AddQuotes(ExpandConstant('{app}\instalador\instalar.ps1')) +
      ' -SoloEntorno -SinAccesos -SinPausa -Destino ' + AddQuotes(ExpandConstant('{app}')) +
      ' -Componentes ' + AddQuotes(Comps);
    try
      if not ExecAndLogOutput(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Params,
        ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode, @OnPsLog) then
        ResultCode := -1;
    except
      Log(GetExceptionMessage);
      ResultCode := -1;
    end;
    WizardForm.ProgressGauge.Position := WizardForm.ProgressGauge.Max;
    WizardForm.FilenameLabel.Caption := '';
    EntornoOk := (ResultCode = 0) and FileExists(ExpandConstant('{app}\.venv\Scripts\pythonw.exe'));
    if not EntornoOk then
      SuppressibleMsgBox('No se pudo preparar Python y las librerías. Revisa tu conexión y vuelve a ejecutar el instalador (retoma donde quedó).' + #13#10#13#10 +
        'Detalle en: ' + ExpandConstant('{app}\instalador\instalar.log'), mbError, MB_OK, IDOK);
  end;
end;
