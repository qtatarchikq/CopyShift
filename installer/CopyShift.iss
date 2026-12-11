#define MyAppName "CopyShift"
#ifndef MyAppVersion
  #define MyAppVersion "2.4.1"
#endif
#ifndef IncludeModels
  #define IncludeModels "1"
#endif
#define MyAppPublisher "qtatarchikq"
#define MyAppExeName "CopyShift.exe"
#define MyAppUserModelId "qtatarchikq.CopyShift.Desktop.2.0"

[Setup]
AppId={{C8B42D1E-7A4F-4E91-9B12-6F0C5E1A94D2}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppCopyright=© 2026 {#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
#if Str(IncludeModels) != "0"
OutputBaseFilename=CopyShift_Setup_{#MyAppVersion}
#else
OutputBaseFilename=CopyShift_Update_{#MyAppVersion}
#endif
SetupIconFile=..\assets\copyshift.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} — Рабочая станция копицентра
Compression=lzma2/fast
SolidCompression=no
WizardStyle=modern dynamic
CloseApplications=force
CloseApplicationsFilter=*.*
RestartApplications=no
VersionInfoVersion={#MyAppVersion}.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoDescription=Установщик CopyShift — Рабочая станция копицентра
VersionInfoCopyright=© 2026 {#MyAppPublisher}

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на Рабочем столе"; GroupDescription: "Дополнительные значки:"
Name: "contextmenu"; Description: "Добавить «Открыть в CopyShift» в меню правой кнопки мыши"; GroupDescription: "Интеграция с Windows:"

[InstallDelete]
; Remove obsolete PyInstaller internal DLLs/assets when upgrading across versions (e.g. v1.x -> v2.x)
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\CopyShift_Fast\*"; DestDir: "{app}"; Excludes: "models\*"; Flags: ignoreversion recursesubdirs createallsubdirs
#if Str(IncludeModels) != "0"
Source: "..\models\*.onnx"; DestDir: "{app}\models"; Flags: ignoreversion
#endif

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelId}"; Comment: "Конвертер фото, PDF и документов для копицентра"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; AppUserModelID: "{#MyAppUserModelId}"; Comment: "Конвертер фото, PDF и документов для копицентра"

[Registry]
; Right-click any file or folder in Windows Explorer -> "Открыть в CopyShift" (per-user HKCU, no admin required)
Root: HKCU; Subkey: "Software\Classes\*\shell\CopyShift"; ValueType: string; ValueName: ""; ValueData: "Открыть в CopyShift"; Tasks: contextmenu; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\*\shell\CopyShift"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\{#MyAppExeName}"",0"; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\*\shell\CopyShift\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\CopyShift"; ValueType: string; ValueName: ""; ValueData: "Открыть папку в CopyShift"; Tasks: contextmenu; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Directory\shell\CopyShift"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\{#MyAppExeName}"",0"; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\CopyShift\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: contextmenu

[Run]
; Normal interactive install finish checkbox
Filename: "{app}\{#MyAppExeName}"; Description: "Запустить {#MyAppName}"; Flags: nowait postinstall skipifsilent
; Deterministic auto-relaunch after silent in-app update (supports both new /AUTORESTART=1 and legacy /RESTARTAPPLICATIONS)
Filename: "{app}\{#MyAppExeName}"; Parameters: "--after-update"; Flags: nowait skipifnotsilent; Check: ShouldAutoRestart

[Code]
function HasCmdFlag(const Flag: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
  begin
    if CompareText(ParamStr(I), Flag) = 0 then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function ShouldAutoRestart: Boolean;
begin
  Result := HasCmdFlag('/AUTORESTART=1') or HasCmdFlag('/RESTARTAPPLICATIONS');
end;
