; Instalador de CameraAI (Inno Setup 6). Lo compila GitHub Actions:
;   ISCC.exe /DAppVersion=0.1.0 /DSourceDir=<...\out\dist\CameraAI> /DOutDir=<...\out\installer> packaging\windows\installer.iss
; Instala por usuario (sin administrador). Los datos (%APPDATA%\CameraAI) NO se borran al desinstalar.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "out\dist\CameraAI"
#endif
#ifndef OutDir
  #define OutDir "out\installer"
#endif
#ifndef OutName
  #define OutName "CameraAI-" + AppVersion + "-setup"
#endif

[Setup]
AppId={{6F1B7C1E-5C0D-4B7E-9A55-CA3E7A1A0C01}
AppName=CameraAI
AppVersion={#AppVersion}
AppPublisher=Servitecsa
DefaultDirName={localappdata}\Programs\CameraAI
DefaultGroupName=CameraAI
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename={#OutName}
SetupIconFile=out\assets\CameraAI.ico
UninstallDisplayIcon={app}\CameraAI.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
CloseApplications=force
RestartApplications=no

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; Flags: unchecked
Name: "autostart"; Description: "Iniciar CameraAI al iniciar sesión en Windows"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\CameraAI"; Filename: "{app}\CameraAI.exe"
Name: "{group}\Desinstalar CameraAI"; Filename: "{uninstallexe}"
Name: "{userdesktop}\CameraAI"; Filename: "{app}\CameraAI.exe"; Tasks: desktopicon
Name: "{userstartup}\CameraAI"; Filename: "{app}\CameraAI.exe"; Tasks: autostart

[Run]
Filename: "{app}\CameraAI.exe"; Description: "Abrir CameraAI"; Flags: nowait postinstall skipifsilent

[Code]
procedure StopCameraAI;
var
  code: Integer;
begin
  { Cierra una versión en marcha (icono de bandeja, servidor y workers) antes de copiar o borrar archivos. }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM CameraAI.exe', '', SW_HIDE, ewWaitUntilTerminated, code);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM CameraAI-cli.exe', '', SW_HIDE, ewWaitUntilTerminated, code);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM go2rtc.exe', '', SW_HIDE, ewWaitUntilTerminated, code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopCameraAI;
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then StopCameraAI;
end;
