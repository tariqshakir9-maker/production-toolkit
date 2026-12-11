; Inno Setup script for Scriptline (built in GitHub Actions).
;
; The installer does not look like a Windows wizard: it is one borderless window made of
; pictures drawn by `python app/installer_art.py app/art` (which also writes layout.iss with
; the sizes used below). Inno Setup still does the real work underneath: copying files,
; shortcuts, the uninstaller. The standard wizard pages exist but stay hidden under our window.
#define AppVersion GetEnv("APP_VERSION")
#include "art\setup\layout.iss"

[Setup]
AppName=Scriptline
; The app was called Production Toolkit until version 1.2. Keeping that as the id makes this an
; update of the same program (one entry in Windows' list of apps), now in a folder of its own name.
AppId=Production Toolkit
UsePreviousAppDir=no
UsePreviousGroup=no
AppVersion={#AppVersion}
AppVerName=Scriptline {#AppVersion}
AppPublisher=Scriptline
DefaultDirName={localappdata}\Programs\Scriptline
DefaultGroupName=Scriptline
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Scriptline-Setup
#ifdef Preview
Compression=none
#else
Compression=lzma2
SolidCompression=yes
#endif
WizardStyle=modern
WizardResizable=no
DisableWelcomePage=no
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableFinishedPage=no
ShowLanguageDialog=no
CloseApplications=no
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\Scriptline.exe
UninstallDisplayName=Scriptline

[Files]
Source: "art\setup\*.bmp"; Flags: dontcopy
Source: "..\dist\Scriptline\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[InstallDelete]
; what the app left behind under its earlier name
Type: filesandordirs; Name: "{localappdata}\Programs\Production Toolkit"
Type: filesandordirs; Name: "{userprograms}\Production Toolkit"
Type: files; Name: "{userdesktop}\Production Toolkit.lnk"

[Icons]
Name: "{group}\Scriptline"; Filename: "{app}\Scriptline.exe"
Name: "{userdesktop}\Scriptline"; Filename: "{app}\Scriptline.exe"

[Run]
Filename: "{app}\Scriptline.exe"; Description: "Open Scriptline now"; Flags: nowait postinstall skipifsilent

[Code]
const
  LOGPIXELSX = 88;
  WM_NCLBUTTONDOWN = $00A1;
  HTCAPTION = 2;
  VK_LBUTTON = 1;
  GA_ROOTOWNER = 3;

type
  TPt = record
    X, Y: Integer;
  end;

function GetDC(Wnd: HWND): LongWord; external 'GetDC@user32.dll stdcall';
function ReleaseDC(Wnd: HWND; DC: LongWord): Integer; external 'ReleaseDC@user32.dll stdcall';
function GetDeviceCaps(DC: LongWord; Index: Integer): Integer; external 'GetDeviceCaps@gdi32.dll stdcall';
function GetSystemMetrics(Index: Integer): Integer; external 'GetSystemMetrics@user32.dll stdcall';
function GetCursorPos(var P: TPt): BOOL; external 'GetCursorPos@user32.dll stdcall';
function ScreenToClient(Wnd: HWND; var P: TPt): BOOL; external 'ScreenToClient@user32.dll stdcall';
function GetAsyncKeyState(Key: Integer): SmallInt; external 'GetAsyncKeyState@user32.dll stdcall';
function GetForegroundWindow: HWND; external 'GetForegroundWindow@user32.dll stdcall';
function GetAncestor(Wnd: HWND; Flags: LongWord): HWND; external 'GetAncestor@user32.dll stdcall';
function ReleaseCapture: BOOL; external 'ReleaseCapture@user32.dll stdcall';
function SetTimer(Wnd: HWND; IDEvent, Elapse, TimerFunc: LongWord): LongWord; external 'SetTimer@user32.dll stdcall';
function KillTimer(Wnd: HWND; IDEvent: LongWord): BOOL; external 'KillTimer@user32.dll stdcall';
function WinGetLong(Wnd: HWND; Index: Integer): LongInt; external 'GetWindowLongW@user32.dll stdcall';
function WinSetLong(Wnd: HWND; Index: Integer; Value: LongInt): LongInt; external 'SetWindowLongW@user32.dll stdcall';
function DwmSetWindowAttribute(Wnd: HWND; Attr: LongWord; var Value: Integer; Size: LongWord): Integer;
  external 'DwmSetWindowAttribute@dwmapi.dll stdcall delayload';

var
  Dpi, ArtDpi, Stage, OrigW, OrigH: Integer;   { Stage: 0 welcome, 1 installing, 2 done }
  Host, BarClip: TPanel;
  Back, BarFill: TBitmapImage;
  BtnInstall, BtnInstallHot, BtnOpen, BtnOpenHot, BtnLater, BtnLaterHot, BtnClose, BtnCloseHot: TBitmapImage;
  Percent: TLabel;
  Wave: array of TBitmapImage;                 { the moving sound wave: one picture per moment }
  WaveAt, TickN: Integer;
  TimerId: LongWord;
  InTick, WasDown: Boolean;

function P(V: Integer): Integer;
begin
  Result := (V * Dpi) div 96;
end;

function Art(Name: String): String;
begin
  Result := Name + '-' + IntToStr(ArtDpi) + '.bmp';
  if not FileExists(ExpandConstant('{tmp}\') + Result) then
    ExtractTemporaryFile(Result);
  Result := ExpandConstant('{tmp}\') + Result;
end;

function Pic(Name: String; X, Y, W, H: Integer): TBitmapImage;
begin
  Result := TBitmapImage.Create(WizardForm);
  Result.Parent := Host;
  Result.SetBounds(P(X), P(Y), P(X + W) - P(X), P(Y + H) - P(Y));
  Result.Stretch := True;
  Result.Bitmap.LoadFromFile(Art(Name));
end;

procedure RoundCorners;
var
  V: Integer;
begin
  V := 2;  { DWMWCP_ROUND: rounded corners and a shadow on Windows 11; ignored on older Windows }
  try
    DwmSetWindowAttribute(WizardForm.Handle, 33, V, 4);
  except
  end;
end;

procedure SetStage(S: Integer);
begin
  Stage := S;
  if S = 0 then
    Back.Bitmap.LoadFromFile(Art('welcome'))
  else if S = 1 then
    Back.Bitmap.LoadFromFile(Art('installing'))
  else
    Back.Bitmap.LoadFromFile(Art('done'));
  BtnInstall.Visible := S = 0;
  BtnOpen.Visible := S = 2;
  BtnLater.Visible := S = 2;
  BtnClose.Visible := S <> 1;
  BtnInstallHot.Visible := False;
  BtnOpenHot.Visible := False;
  BtnLaterHot.Visible := False;
  BtnCloseHot.Visible := False;
  BarClip.Visible := S = 1;
  Percent.Visible := S = 1;
end;

procedure GoNext;
begin
  WizardForm.NextButton.OnClick(WizardForm.NextButton);
end;

procedure InstallClick(Sender: TObject);
begin
  if Stage = 0 then
    GoNext;
end;

procedure OpenClick(Sender: TObject);
begin
  if Stage = 2 then
    GoNext;  { the hidden "Open Scriptline now" box is ticked, so Finish opens the app }
end;

procedure LaterClick(Sender: TObject);
begin
  if Stage = 2 then
  begin
    if WizardForm.RunList.Items.Count > 0 then
      WizardForm.RunList.Checked[0] := False;
    GoNext;
  end;
end;

procedure CloseClick(Sender: TObject);
begin
  if Stage = 0 then
    WizardForm.Close
  else if Stage = 2 then
    LaterClick(Sender);
end;

function Over(B: TBitmapImage; Pt: TPt): Boolean;
begin
  Result := False;
  if B.Visible then
    if (Pt.X >= B.Left) and (Pt.X < B.Left + B.Width) then
      if (Pt.Y >= B.Top) and (Pt.Y < B.Top + B.Height) then
        Result := True;
end;

procedure Light(B: TBitmapImage; Want: Boolean);
begin
  if B.Visible <> Want then
    B.Visible := Want;
end;

{ Runs many times a second: moves the sound wave on, lights up the button under the mouse, and lets
  the window be dragged by any empty part of it (it has no title bar). }
procedure Tick(Wnd: HWND; Msg, Id, Time: LongWord);
var
  Pt: TPt;
  Inside, Down: Boolean;
  Hot, Next: Integer;
begin
  if InTick or (Host = nil) then
    exit;
  InTick := True;
  try
    TickN := TickN + 1;
    if (TickN mod 3 = 0) and (GetArrayLength(Wave) > 1) and Host.Visible then
    begin
      Next := (WaveAt + 1) mod GetArrayLength(Wave);
      Wave[Next].Visible := True;
      Wave[WaveAt].Visible := False;
      WaveAt := Next;
    end;
    GetCursorPos(Pt);
    ScreenToClient(WizardForm.Handle, Pt);
    Inside := False;
    if (Pt.X >= 0) and (Pt.Y >= 0) and (Pt.X < Host.Width) and (Pt.Y < Host.Height) then
      if GetAncestor(GetForegroundWindow, GA_ROOTOWNER) = GetAncestor(WizardForm.Handle, GA_ROOTOWNER) then
        Inside := True;
    Hot := 0;
    if Inside then
    begin
      if Over(BtnClose, Pt) then Hot := 1
      else if Over(BtnInstall, Pt) then Hot := 2
      else if Over(BtnOpen, Pt) then Hot := 3
      else if Over(BtnLater, Pt) then Hot := 4;
    end;
    Light(BtnCloseHot, Hot = 1);
    Light(BtnInstallHot, Hot = 2);
    Light(BtnOpenHot, Hot = 3);
    Light(BtnLaterHot, Hot = 4);
    Down := GetAsyncKeyState(VK_LBUTTON) < 0;
    if Down and (not WasDown) and Inside and (Hot = 0) then
    begin
      WasDown := True;
      ReleaseCapture;
      SendMessage(WizardForm.Handle, WM_NCLBUTTONDOWN, HTCAPTION, 0);  { returns when the drag ends }
      Down := False;
    end;
    WasDown := Down;
  finally
    InTick := False;
  end;
end;

procedure InitializeWizard;
var
  DC: LongWord;
  I: Integer;
begin
  if WizardSilent then
    exit;
  DC := GetDC(0);
  Dpi := GetDeviceCaps(DC, LOGPIXELSX);
  ReleaseDC(0, DC);
  if Dpi < 96 then Dpi := 96;
  if Dpi >= 192 then ArtDpi := 192
  else if Dpi >= 168 then ArtDpi := 168
  else if Dpi >= 144 then ArtDpi := 144
  else if Dpi >= 120 then ArtDpi := 120
  else ArtDpi := 96;

  OrigW := WizardForm.ClientWidth;
  OrigH := WizardForm.ClientHeight;
  WizardForm.BorderStyle := bsNone;
  WizardForm.ClientWidth := P({#UiW});
  WizardForm.ClientHeight := P({#UiH});
  WizardForm.Left := (GetSystemMetrics(0) - WizardForm.Width) div 2;
  WizardForm.Top := (GetSystemMetrics(1) - WizardForm.Height) div 2;

  Host := TPanel.Create(WizardForm);
  Host.Parent := WizardForm;
  Host.BevelOuter := bvNone;
  Host.ParentBackground := False;
  Host.Color := $0D0807;
  Host.SetBounds(0, 0, P({#UiW}), P({#UiH}));

  Back := Pic('welcome', 0, 0, {#UiW}, {#UiH});
  BtnInstall := Pic('install', {#InstallX}, {#InstallY}, {#InstallW}, {#InstallH});
  BtnInstallHot := Pic('install-hover', {#InstallX}, {#InstallY}, {#InstallW}, {#InstallH});
  BtnOpen := Pic('open', {#OpenX}, {#OpenY}, {#OpenW}, {#OpenH});
  BtnOpenHot := Pic('open-hover', {#OpenX}, {#OpenY}, {#OpenW}, {#OpenH});
  BtnLater := Pic('later', {#LaterX}, {#LaterY}, {#LaterW}, {#LaterH});
  BtnLaterHot := Pic('later-hover', {#LaterX}, {#LaterY}, {#LaterW}, {#LaterH});
  BtnClose := Pic('close', {#CloseX}, {#CloseY}, {#CloseW}, {#CloseH});
  BtnCloseHot := Pic('close-hover', {#CloseX}, {#CloseY}, {#CloseW}, {#CloseH});
  BtnInstall.OnClick := @InstallClick;
  BtnInstallHot.OnClick := @InstallClick;
  BtnOpen.OnClick := @OpenClick;
  BtnOpenHot.OnClick := @OpenClick;
  BtnLater.OnClick := @LaterClick;
  BtnLaterHot.OnClick := @LaterClick;
  BtnClose.OnClick := @CloseClick;
  BtnCloseHot.OnClick := @CloseClick;
  BtnInstallHot.Cursor := crHand;
  BtnOpenHot.Cursor := crHand;
  BtnLaterHot.Cursor := crHand;
  BtnCloseHot.Cursor := crHand;

  BarClip := TPanel.Create(WizardForm);
  BarClip.Parent := Host;
  BarClip.BevelOuter := bvNone;
  BarClip.ParentBackground := False;
  BarClip.Color := $2E2826;
  BarClip.SetBounds(P({#BarX}), P({#BarY}), 0, P({#BarY} + {#BarH}) - P({#BarY}));
  BarFill := TBitmapImage.Create(WizardForm);
  BarFill.Parent := BarClip;
  BarFill.SetBounds(0, 0, P({#BarX} + {#BarW}) - P({#BarX}), P({#BarY} + {#BarH}) - P({#BarY}));
  BarFill.Stretch := True;
  BarFill.Bitmap.LoadFromFile(Art('barfull'));

  Percent := TLabel.Create(WizardForm);
  Percent.Parent := Host;
  Percent.AutoSize := False;
  Percent.Transparent := True;
  Percent.Font.Name := 'Segoe UI';
  Percent.Font.Size := 9;
  Percent.Font.Color := $B4A09A;
  Percent.Caption := 'Starting...';
  Percent.SetBounds(P({#PercentX}), P({#PercentY}), P({#PercentW}), P({#PercentH}));

  SetArrayLength(Wave, {#Waves});
  for I := 0 to {#Waves} - 1 do
  begin
    Wave[I] := Pic('wave' + IntToStr(I), {#WaveX}, {#WaveY}, {#WaveW}, {#WaveH});
    Wave[I].Visible := I = 0;
  end;

  SetStage(0);
  Host.BringToFront;
  RoundCorners;
  try
    { everything is painted off screen first and shown in one go, so the moving wave never flickers }
    WinSetLong(WizardForm.Handle, -20, WinGetLong(WizardForm.Handle, -20) or $02000000);
  except
  end;
  TimerId := SetTimer(0, 0, 30, CreateCallback(@Tick));
end;

procedure ShowPlainWizard;
begin
  { Something needs the user's answer on a standard page: show the normal wizard again. }
  Host.Visible := False;
  WizardForm.BorderStyle := bsDialog;
  WizardForm.ClientWidth := OrigW;
  WizardForm.ClientHeight := OrigH;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if Host = nil then
    exit;
  if CurPageID = wpWelcome then
    SetStage(0)
  else if CurPageID = wpFinished then
    SetStage(2)
  else if (CurPageID = wpInstalling) or (CurPageID = wpPreparing) or (CurPageID = wpReady) then
  begin
    if Stage <> 1 then
      SetStage(1);  { "preparing" passes in a moment; it looks the same as installing }
  end
  else
  begin
    ShowPlainWizard;
    exit;
  end;
  Host.BringToFront;
  RoundCorners;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
var
  Pm: Integer;
begin
  if (Host = nil) or (MaxProgress <= 0) then
    exit;
  if MaxProgress > 100000 then
    Pm := CurProgress div (MaxProgress div 1000)
  else
    Pm := (CurProgress * 1000) div MaxProgress;
  if Pm > 1000 then Pm := 1000;
  if Pm < 0 then Pm := 0;
  BarClip.Width := (BarFill.Width * Pm) div 1000;
  Percent.Caption := IntToStr(Pm div 10) + '%';
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID <> wpWelcome) and (PageID <> wpFinished);
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if Host = nil then
    exit;
  Confirm := False;                  { no "Exit Setup?" box: the cross simply closes }
  if CurPageID = wpInstalling then
    Cancel := False;                 { never stop half-way through copying }
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  R: Integer;
begin
  { An older copy that is still open would block its own files: close it first. }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM Scriptline.exe', '', SW_HIDE, ewWaitUntilTerminated, R);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM ProductionToolkit.exe', '', SW_HIDE, ewWaitUntilTerminated, R);
  Result := '';
end;

procedure DeinitializeSetup;
begin
  if TimerId <> 0 then
    KillTimer(0, TimerId);
end;
