; Inno Setup script for Clearline (built in GitHub Actions by .github/workflows/clearline-windows.yml).
;
; Like Scriptline's installer (app/installer.iss) it does not look like a Windows wizard: it is one
; borderless window made of pictures drawn by `python app/clearline_installer_art.py app/art/clearline`
; (which also writes layout.iss with the sizes used below). Inno Setup still does the real work
; underneath: copying files, shortcuts, the uninstaller. The standard wizard pages stay hidden.
;
; Clearline is a separate program from Scriptline: its own id, folder, shortcuts and uninstaller.
; Nothing here touches Scriptline's install.
#define AppVersion GetEnv("APP_VERSION")
#include "art\clearline\setup\layout.iss"

[Setup]
AppName=Clearline
; Clearline's own id (never Scriptline's "Production Toolkit"): one entry of its own in Windows' list of apps.
AppId={{39B54CFD-DCEC-4510-95EE-CB41DA963ABB}
AppVersion={#AppVersion}
AppVerName=Clearline {#AppVersion}
AppPublisher=Clearline
; Program Files\Clearline: Windows asks once ("allow this app to make changes?") before the window opens.
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DefaultDirName={autopf}\Clearline
DisableProgramGroupPage=yes
UsePreviousAppDir=no
OutputDir=..\dist
OutputBaseFilename=Clearline-Setup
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
DisableReadyPage=yes
DisableFinishedPage=no
ShowLanguageDialog=no
CloseApplications=no
SetupIconFile=clearline.ico
UninstallDisplayIcon={app}\Clearline.exe
UninstallDisplayName=Clearline

[Files]
Source: "art\clearline\setup\*.bmp"; Flags: dontcopy
Source: "..\dist\Clearline\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Clearline"; Filename: "{app}\Clearline.exe"
Name: "{autodesktop}\Clearline"; Filename: "{app}\Clearline.exe"; Check: WantDesktop

[Run]
; runasoriginaluser: the app opens as the person, not as administrator (so dragging files onto it works)
Filename: "{app}\Clearline.exe"; Description: "Open Clearline now"; Flags: nowait postinstall skipifsilent runasoriginaluser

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
  ScOn, ScOnHot, ScOff, ScOffHot: TBitmapImage;   { the "Desktop shortcut" switch, ticked and not }
  WantShortcut: Boolean;
  Percent: TLabel;
  Sweep: array of TBitmapImage;                 { the before/after strip: one picture per moment }
  SweepAt, TickN: Integer;
  TimerId: LongWord;
  InTick, WasDown: Boolean;

function WantDesktop: Boolean;
begin
  Result := WantShortcut;
end;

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

procedure ShowShortcut(Hot: Boolean);
begin
  ScOn.Visible := (Stage = 0) and WantShortcut;
  ScOff.Visible := (Stage = 0) and (not WantShortcut);
  ScOnHot.Visible := (Stage = 0) and WantShortcut and Hot;
  ScOffHot.Visible := (Stage = 0) and (not WantShortcut) and Hot;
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
  ShowShortcut(False);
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

procedure ShortcutClick(Sender: TObject);
begin
  if Stage = 0 then
  begin
    WantShortcut := not WantShortcut;
    ShowShortcut(True);
  end;
end;

procedure OpenClick(Sender: TObject);
begin
  if Stage = 2 then
    GoNext;  { the hidden "Open Clearline now" box is ticked, so Finish opens the app }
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

{ Runs many times a second: moves the before/after divider on, lights up the button under the mouse,
  and lets the window be dragged by any empty part of it (it has no title bar). }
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
    if (TickN mod 3 = 0) and (GetArrayLength(Sweep) > 1) and Host.Visible then
    begin
      Next := (SweepAt + 1) mod GetArrayLength(Sweep);
      Sweep[Next].Visible := True;
      Sweep[SweepAt].Visible := False;
      SweepAt := Next;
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
      else if Over(BtnLater, Pt) then Hot := 4
      else if Over(ScOn, Pt) or Over(ScOff, Pt) then Hot := 5;
    end;
    Light(BtnCloseHot, Hot = 1);
    Light(BtnInstallHot, Hot = 2);
    Light(BtnOpenHot, Hot = 3);
    Light(BtnLaterHot, Hot = 4);
    if Stage = 0 then
    begin
      Light(ScOnHot, (Hot = 5) and WantShortcut);
      Light(ScOffHot, (Hot = 5) and (not WantShortcut));
    end;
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
  WantShortcut := True;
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
  Host.Color := $0C0706;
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
  ScOn := Pic('shortcut-on', {#ShortcutX}, {#ShortcutY}, {#ShortcutW}, {#ShortcutH});
  ScOff := Pic('shortcut-off', {#ShortcutX}, {#ShortcutY}, {#ShortcutW}, {#ShortcutH});
  ScOnHot := Pic('shortcut-on-hover', {#ShortcutX}, {#ShortcutY}, {#ShortcutW}, {#ShortcutH});
  ScOffHot := Pic('shortcut-off-hover', {#ShortcutX}, {#ShortcutY}, {#ShortcutW}, {#ShortcutH});
  BtnInstall.OnClick := @InstallClick;
  BtnInstallHot.OnClick := @InstallClick;
  BtnOpen.OnClick := @OpenClick;
  BtnOpenHot.OnClick := @OpenClick;
  BtnLater.OnClick := @LaterClick;
  BtnLaterHot.OnClick := @LaterClick;
  BtnClose.OnClick := @CloseClick;
  BtnCloseHot.OnClick := @CloseClick;
  ScOn.OnClick := @ShortcutClick;
  ScOff.OnClick := @ShortcutClick;
  ScOnHot.OnClick := @ShortcutClick;
  ScOffHot.OnClick := @ShortcutClick;
  BtnInstallHot.Cursor := crHand;
  BtnOpenHot.Cursor := crHand;
  BtnLaterHot.Cursor := crHand;
  BtnCloseHot.Cursor := crHand;
  ScOnHot.Cursor := crHand;
  ScOffHot.Cursor := crHand;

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

  SetArrayLength(Sweep, {#Sweeps});
  for I := 0 to {#Sweeps} - 1 do
  begin
    Sweep[I] := Pic('sweep' + IntToStr(I), {#SweepX}, {#SweepY}, {#SweepW}, {#SweepH});
    Sweep[I].Visible := I = 0;
  end;

  SetStage(0);
  Host.BringToFront;
  RoundCorners;
  try
    { everything is painted off screen first and shown in one go, so the moving strip never flickers }
    WinSetLong(WizardForm.Handle, -20, WinGetLong(WizardForm.Handle, -20) or $02000000);
  except
  end;
  TimerId := SetTimer(0, 0, 30, CreateCallback(@Tick));
end;

procedure ShowPlainWizard;
begin
  { Something needs the person's answer on a standard page: show the normal wizard again. }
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
  { An older copy of Clearline that is still open would block its own files: close it first.
    Only Clearline: Scriptline is a different program and is left alone. }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM Clearline.exe', '', SW_HIDE, ewWaitUntilTerminated, R);
  Result := '';
end;

procedure DeinitializeSetup;
begin
  if TimerId <> 0 then
    KillTimer(0, TimerId);
end;
