; Inno Setup script for Production Toolkit (built in GitHub Actions).
; The pictures in app\art and the icon are drawn by `python -m toolkit.brand app/icon.ico app/art`.
#define AppVersion GetEnv("APP_VERSION")
[Setup]
AppName=Production Toolkit
AppVersion={#AppVersion}
AppVerName=Production Toolkit {#AppVersion}
AppPublisher=Production Toolkit
DefaultDirName={localappdata}\Programs\Production Toolkit
DefaultGroupName=Production Toolkit
DisableProgramGroupPage=yes
DisableDirPage=auto
DisableWelcomePage=no
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ProductionToolkit-Setup
Compression=lzma2
SolidCompression=yes
; Dark, like the app, with a dark title bar
WizardStyle=modern dark includetitlebar
WizardImageFile=art\wizard-202.bmp,art\wizard-269.bmp,art\wizard-336.bmp,art\wizard-430.bmp
WizardSmallImageFile=art\small-58.png,art\small-73.png,art\small-87.png,art\small-102.png,art\small-116.png
WizardImageStretch=yes
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\ProductionToolkit.exe
UninstallDisplayName=Production Toolkit
CloseApplications=yes

[Messages]
WelcomeLabel1=Welcome to Production Toolkit
WelcomeLabel2=This installs Production Toolkit {#AppVersion} on this computer: subtitles from your videos, and script breakdowns, shooting schedules and coverage from your scripts.%n%nIt takes about a minute and needs no administrator rights. Click Next to continue.
FinishedHeadingLabel=Production Toolkit is ready
FinishedLabel=Production Toolkit is installed. Open it from the Start menu or the desktop shortcut.%n%nThe first time it opens, it shows how to connect Claude (one time only).
ClickFinish=Click Finish to close this window.

[Tasks]
Name: "desktopicon"; Description: "Put a shortcut on the desktop"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\ProductionToolkit\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Production Toolkit"; Filename: "{app}\ProductionToolkit.exe"
Name: "{userdesktop}\Production Toolkit"; Filename: "{app}\ProductionToolkit.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ProductionToolkit.exe"; Description: "Open Production Toolkit now"; Flags: nowait postinstall skipifsilent
