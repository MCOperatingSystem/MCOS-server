; Inno Setup: the Windows installer of MC OS Server (built by build.ps1 in CI).
; Installs for the person who runs it, so Windows doesn't ask for an administrator.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#ifdef Arm64
  #define Arch "arm64"
  #define Suffix "-windows-arm64-setup"
#else
  #define Arch "x64compatible"
  #define Suffix "-windows-setup"
#endif

[Setup]
AppId={{2D7A139F-05A0-5B13-B849-A74D5B459C65}
AppName=MC OS Server
AppVersion={#AppVersion}
AppPublisher=MC OS
AppPublisherURL=https://github.com/MCOperatingSystem/MCOS-server
DefaultDirName={autopf}\MC OS Server
DisableProgramGroupPage=yes
DisableDirPage=auto
OutputDir=..\..\out
OutputBaseFilename=mcos-server-{#AppVersion}{#Suffix}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed={#Arch}
ArchitecturesInstallIn64BitMode={#Arch}
PrivilegesRequired=lowest
WizardStyle=modern
UninstallDisplayName=MC OS Server
CloseApplications=force
RestartApplications=no
#ifdef Sign
SignTool=mcos
#endif

[Tasks]
Name: "desktopicon"; Description: "Put MC OS Server on the desktop"; Flags: unchecked

[InstallDelete]
; an update must not leave the older version's files behind
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\MC OS Server\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\MC OS Server"; Filename: "{app}\MC OS Server.exe"
Name: "{autodesktop}\MC OS Server"; Filename: "{app}\MC OS Server.exe"; Tasks: desktopicon

[Run]
; what ran before an update goes on, and automatic backups are made without opening the app
Filename: "{app}\MC OS Server.exe"; Parameters: "--background"; Flags: nowait skipifdoesntexist; Check: WasHere
Filename: "{app}\MC OS Server.exe"; Description: "Open MC OS Server"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\MC OS Server.exe"; Parameters: "--quit-background"; Flags: skipifdoesntexist; RunOnceId: "stop"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "MC OS Server"; ValueType: none; Flags: uninsdeletevalue dontcreatekey

[Code]
var
  Before: Boolean;

function WasHere: Boolean;
begin
  Result := Before;
end;

// an update: the servers save and stop first (big worlds take a while)
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Before := FileExists(ExpandConstant('{app}\MC OS Server.exe'));
  if Before then
    Exec(ExpandConstant('{app}\MC OS Server.exe'), '--quit-background', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;
