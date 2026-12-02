; Inno Setup script - builds the normal Windows installer AND uninstaller for MY DESK.
#define AppName "MY DESK"
#define AppVersion "1.0.0"

[Setup]
AppId={{8E5C2C54-5B7D-4E54-9C77-2F0B6D6A3A11}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={autopf}\MYDESK
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\installer_out
OutputBaseFilename=MYDESK-Setup
SetupIconFile=..\assets\mydesk.ico
UninstallDisplayIcon={app}\MYDESK.exe
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\MYDESK\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\MYDESK.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\MYDESK.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MYDESK.exe"; Description: "Start MY DESK"; Flags: nowait postinstall skipifsilent

[Code]
// The uninstaller is a normal one. It never deletes your data unless you say Yes here.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if MsgBox('Also permanently delete your MY DESK workbooks and settings?' + #13#10 + #13#10 +
              'Choose No to keep them (recommended).', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{localappdata}\MyDesk'), True, True, True);
  end;
end;
