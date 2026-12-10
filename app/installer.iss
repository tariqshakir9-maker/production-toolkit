; Inno Setup script for Subtitle Maker (built in GitHub Actions)
#define AppVersion GetEnv("APP_VERSION")
[Setup]
AppName=Subtitle Maker
AppVersion={#AppVersion}
AppPublisher=Subtitle Maker
DefaultDirName={localappdata}\Programs\Subtitle Maker
DefaultGroupName=Subtitle Maker
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=SubtitleMaker-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\SubtitleMaker.exe

[Files]
Source: "..\dist\SubtitleMaker\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Subtitle Maker"; Filename: "{app}\SubtitleMaker.exe"
Name: "{userdesktop}\Subtitle Maker"; Filename: "{app}\SubtitleMaker.exe"

[Run]
Filename: "{app}\SubtitleMaker.exe"; Description: "Open Subtitle Maker now"; Flags: nowait postinstall skipifsilent
