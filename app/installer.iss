; Inno Setup script for Production Toolkit (built in GitHub Actions)
#define AppVersion GetEnv("APP_VERSION")
[Setup]
AppName=Production Toolkit
AppVersion={#AppVersion}
AppPublisher=Production Toolkit
DefaultDirName={localappdata}\Programs\Production Toolkit
DefaultGroupName=Production Toolkit
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ProductionToolkit-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\ProductionToolkit.exe

[Files]
Source: "..\dist\ProductionToolkit\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Production Toolkit"; Filename: "{app}\ProductionToolkit.exe"
Name: "{userdesktop}\Production Toolkit"; Filename: "{app}\ProductionToolkit.exe"

[Run]
Filename: "{app}\ProductionToolkit.exe"; Description: "Open Production Toolkit now"; Flags: nowait postinstall skipifsilent
