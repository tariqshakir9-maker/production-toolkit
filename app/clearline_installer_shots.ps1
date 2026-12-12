# Runs Clearline's installer on the build machine and prints a picture of each stage into the build log
# (between CLEARLINE_NAME_PNG_BASE64_START / _END lines), so the look can be checked without a Windows PC.
# Also checks Clearline went where it should and that Scriptline's install was not touched.
#   -Mouse   also tests hovering, the desktop-shortcut switch, clicking the buttons and dragging the window.
param([string]$Setup = "dist\Clearline-Setup.exe", [int]$MaxInstallSeconds = 240, [switch]$Mouse)

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public class ClNative {
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint flags, int dx, int dy, uint data, UIntPtr extra);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int n);
  delegate bool EnumProc(IntPtr h, IntPtr l);
  public struct RECT { public int L, T, R, B; }
  // The installer's real window: visible, with this title, and not the zero-height helper window.
  public static IntPtr Find(string title) {
    IntPtr found = IntPtr.Zero;
    EnumWindows(delegate(IntPtr h, IntPtr l) {
      var s = new System.Text.StringBuilder(256); GetWindowText(h, s, 256); RECT r;
      if (s.ToString() == title && IsWindowVisible(h) && GetWindowRect(h, out r) && r.B - r.T > 100) { found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
}
"@
$scr = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$W = 800; $H = 480
$Title = "Setup - Clearline"

function WinRect {
  $h = [ClNative]::Find($Title)
  $r = New-Object ClNative+RECT
  if ($h -ne [IntPtr]::Zero -and [ClNative]::GetWindowRect($h, [ref]$r)) { return $r }
  $r.L = [int](($scr.Width - $W) / 2); $r.T = [int](($scr.Height - $H) / 2); $r.R = $r.L + $W; $r.B = $r.T + $H
  return $r
}
function HaveWindow { return ([ClNative]::Find($Title) -ne [IntPtr]::Zero) }
function Shot($name) {
  $r = WinRect
  "WINDOW ${name}: left=$($r.L) top=$($r.T) width=$($r.R - $r.L) height=$($r.B - $r.T)"
  $m = 36
  $x = [Math]::Max(0, $r.L - $m); $y = [Math]::Max(0, $r.T - $m)
  $w = [Math]::Min($scr.Width - $x, $r.R - $r.L + 2 * $m); $h = [Math]::Min($scr.Height - $y, $r.B - $r.T + 2 * $m)
  $img = New-Object System.Drawing.Bitmap $w, $h
  $g = [System.Drawing.Graphics]::FromImage($img)
  $g.CopyFromScreen($x, $y, 0, 0, (New-Object System.Drawing.Size $w, $h))
  $file = Join-Path $PWD "clearline_installer_$name.png"
  $img.Save($file)
  "CLEARLINE_${name}_PNG_BASE64_START"; [Convert]::ToBase64String([IO.File]::ReadAllBytes($file)); "CLEARLINE_${name}_PNG_BASE64_END"
}
function MoveTo($dx, $dy) { $r = WinRect; [ClNative]::SetCursorPos($r.L + $dx, $r.T + $dy) | Out-Null; Start-Sleep -Milliseconds 350 }
function Click { [ClNative]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 60; [ClNative]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero) }

$installed = Join-Path $env:ProgramFiles "Clearline"
$startLink = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\Clearline.lnk"
$desktopLink = Join-Path $env:PUBLIC "Desktop\Clearline.lnk"
Remove-Item $desktopLink -ErrorAction SilentlyContinue
# a pretend Scriptline install: Clearline's installer must leave it exactly as it was
$scriptline = Join-Path $env:LOCALAPPDATA "Programs\Scriptline"
New-Item -ItemType Directory $scriptline -Force | Out-Null
Set-Content (Join-Path $scriptline 'Scriptline.exe') 'pretend'
$proc = Start-Process $Setup -PassThru
# a big installer can take a while to show (virus scan first): wait for its window at full size
$waited = 0
while ($waited -lt 120) {
  $r = WinRect
  if ((HaveWindow) -and ($r.B - $r.T) -ge ($H - 4)) { break }
  Start-Sleep -Seconds 1; $waited += 1
}
"INSTALLER WINDOW READY AFTER: $waited s"
Start-Sleep -Seconds 3
$sh = New-Object -ComObject WScript.Shell
$null = $sh.AppActivate($Title)
Start-Sleep -Seconds 1
[ClNative]::SetCursorPos(5, 5) | Out-Null
Shot "WELCOME"
if ($Mouse) {
  # the desktop-shortcut switch: hover, untick, tick again (it must end up ticked)
  MoveTo 640 288; Shot "SHORTCUT_HOVER"
  Click; Start-Sleep -Milliseconds 400; Shot "SHORTCUT_OFF"
  Click; Start-Sleep -Milliseconds 400
  MoveTo 454 288; Shot "WELCOME_HOVER"
  Click
} else {
  $sh.SendKeys("{ENTER}")
}
Start-Sleep -Milliseconds 700
Shot "INSTALLING"
Start-Sleep -Milliseconds 1200
Shot "INSTALLING_LATER"   # the before/after divider should have moved between these two
$t = 0
while ($t -lt $MaxInstallSeconds -and -not (Test-Path $startLink)) { Start-Sleep -Seconds 1; $t += 1 }
Start-Sleep -Seconds 5
[ClNative]::SetCursorPos(5, 5) | Out-Null
Shot "DONE"
if ($Mouse) {
  MoveTo 453 288; Shot "DONE_HOVER"
  # drag the window by an empty part of it
  MoveTo 520 60
  [ClNative]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 300
  1..12 | ForEach-Object { [ClNative]::mouse_event(1, 6, 4, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 40 }
  [ClNative]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 400
  [ClNative]::SetCursorPos(5, 5) | Out-Null
  Shot "DRAGGED"
  MoveTo 453 288; Click   # Open Clearline
  Start-Sleep -Seconds 6
  "SETUP STILL RUNNING AFTER OPEN: $(-not $proc.HasExited)"
  "APP STARTED: $([bool](Get-Process Clearline -ErrorAction SilentlyContinue))"
}
"INSTALLED IN PROGRAM FILES: $(Test-Path (Join-Path $installed 'Clearline.exe'))  ($installed)"
"START MENU SHORTCUT: $(Test-Path $startLink)"
"DESKTOP SHORTCUT: $(Test-Path $desktopLink)"
"SCRIPTLINE LEFT ALONE: $((Get-Content (Join-Path $scriptline 'Scriptline.exe') -ErrorAction SilentlyContinue) -eq 'pretend')"
$un = Get-ItemProperty "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{39B54CFD-DCEC-4510-95EE-CB41DA963ABB}_is1" -ErrorAction SilentlyContinue
"IN WINDOWS' LIST OF APPS AS: $($un.DisplayName) $($un.DisplayVersion)"
Stop-Process -Name Clearline -Force -ErrorAction SilentlyContinue
if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
Get-Process | Where-Object { $_.ProcessName -like "Clearline-Setup*" } | Stop-Process -Force -ErrorAction SilentlyContinue
Remove-Item $scriptline -Recurse -Force -ErrorAction SilentlyContinue
exit 0
