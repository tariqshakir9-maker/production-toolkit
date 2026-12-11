# Runs the installer on the build machine and prints a picture of each stage into the build log
# (between NAME_PNG_BASE64_START / _END lines), so the look can be checked without a Windows PC.
#   -Mouse   also tests hovering, clicking the buttons and dragging the window with the mouse.
param([string]$Setup = "dist\Scriptline-Setup.exe", [int]$MaxInstallSeconds = 240, [switch]$Mouse)

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public class Native {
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

function WinRect {
  $h = [Native]::Find("Setup - Scriptline")
  $r = New-Object Native+RECT
  if ($h -ne [IntPtr]::Zero -and [Native]::GetWindowRect($h, [ref]$r)) { return $r }
  $r.L = [int](($scr.Width - $W) / 2); $r.T = [int](($scr.Height - $H) / 2); $r.R = $r.L + $W; $r.B = $r.T + $H
  return $r
}
function HaveWindow { return ([Native]::Find("Setup - Scriptline") -ne [IntPtr]::Zero) }
function Shot($name) {
  $r = WinRect
  "WINDOW ${name}: left=$($r.L) top=$($r.T) width=$($r.R - $r.L) height=$($r.B - $r.T)"
  $m = 36
  $x = [Math]::Max(0, $r.L - $m); $y = [Math]::Max(0, $r.T - $m)
  $w = [Math]::Min($scr.Width - $x, $r.R - $r.L + 2 * $m); $h = [Math]::Min($scr.Height - $y, $r.B - $r.T + 2 * $m)
  $img = New-Object System.Drawing.Bitmap $w, $h
  $g = [System.Drawing.Graphics]::FromImage($img)
  $g.CopyFromScreen($x, $y, 0, 0, (New-Object System.Drawing.Size $w, $h))
  $file = Join-Path $PWD "installer_$name.png"
  $img.Save($file)
  "${name}_PNG_BASE64_START"; [Convert]::ToBase64String([IO.File]::ReadAllBytes($file)); "${name}_PNG_BASE64_END"
}
function MoveTo($dx, $dy) { $r = WinRect; [Native]::SetCursorPos($r.L + $dx, $r.T + $dy) | Out-Null; Start-Sleep -Milliseconds 350 }
function Click { [Native]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 60; [Native]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero) }

$installed = Join-Path $env:LOCALAPPDATA "Programs\Scriptline"
Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Scriptline.lnk') -ErrorAction SilentlyContinue
# pretend the app is already installed under its earlier name: the installer should clear that away
$oldDir = Join-Path $env:LOCALAPPDATA "Programs\Production Toolkit"
$oldLink = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Production Toolkit.lnk'
New-Item -ItemType Directory $oldDir -Force | Out-Null
Set-Content (Join-Path $oldDir 'ProductionToolkit.exe') 'old'
Set-Content $oldLink 'old'
$proc = Start-Process $Setup -PassThru
# a big installer can take a while to show (virus scan first): wait for its window at full size, not a fixed time
$waited = 0
while ($waited -lt 120) {
  $r = WinRect
  if ((HaveWindow) -and ($r.B - $r.T) -ge ($H - 4)) { break }
  Start-Sleep -Seconds 1; $waited += 1
}
"INSTALLER WINDOW READY AFTER: $waited s"
Start-Sleep -Seconds 3
$sh = New-Object -ComObject WScript.Shell
$null = $sh.AppActivate("Setup - Scriptline")
Start-Sleep -Seconds 1
[Native]::SetCursorPos(5, 5) | Out-Null
Shot "WELCOME"
if ($Mouse) {
  MoveTo 458 286; Shot "WELCOME_HOVER"
  Click
} else {
  $sh.SendKeys("{ENTER}")
}
Start-Sleep -Milliseconds 700
Shot "INSTALLING"
Start-Sleep -Milliseconds 1200
Shot "INSTALLING_LATER"   # the sound wave should have moved on between these two
$t = 0
$shortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Scriptline.lnk'   # made after the files
while ($t -lt $MaxInstallSeconds -and -not (Test-Path $shortcut)) { Start-Sleep -Seconds 1; $t += 1 }
Start-Sleep -Seconds 5
[Native]::SetCursorPos(5, 5) | Out-Null
Shot "DONE"
if ($Mouse) {
  MoveTo 453 286; Shot "DONE_HOVER"
  # drag the window by an empty part of it
  MoveTo 520 60
  [Native]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 300
  1..12 | ForEach-Object { [Native]::mouse_event(1, 6, 4, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 40 }
  [Native]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 400
  [Native]::SetCursorPos(5, 5) | Out-Null
  Shot "DRAGGED"
  MoveTo 453 286; Click   # Open Scriptline
  Start-Sleep -Seconds 4
  "SETUP STILL RUNNING AFTER OPEN: $(-not $proc.HasExited)"
  "APP STARTED: $([bool](Get-Process Scriptline -ErrorAction SilentlyContinue))"
}
"OLD NAME CLEARED AWAY: $(-not (Test-Path $oldDir) -and -not (Test-Path $oldLink))"
"INSTALLED FILES PRESENT: $(Test-Path (Join-Path $installed 'Scriptline.exe'))"
"DESKTOP SHORTCUT: $(Test-Path (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Scriptline.lnk'))"
Stop-Process -Name Scriptline -Force -ErrorAction SilentlyContinue
if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
Get-Process | Where-Object { $_.ProcessName -like "Scriptline-Setup*" } | Stop-Process -Force -ErrorAction SilentlyContinue
exit 0
