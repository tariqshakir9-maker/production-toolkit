# Pictures of Cutline on real Windows, printed into the build log (between CUTLINE_<NAME>_PNG_BASE64_START
# and _END lines) and saved in -Out, so the look can be checked without a Windows PC.
#
# The app runs with its stand-in engine (CUTLINE_DEMO=1) and walks through every screen and pop-up by
# itself (CUTLINE_TOUR=1), printing "CUTLINE_TOUR <name> x= y= w= h=" each time a screen is ready; this
# script photographs the window at that moment. It does that at each size in -Sizes.
#   -Exe <path>          shoot the built app (default: python -m toolkit.trailer, from the source)
#   -Installer <setup>   instead, run that installer and shoot its stages (welcome, installing, done)
param(
  [string]$Exe = "",
  [string[]]$Sizes = @("1180x760", "1920x1080"),
  [string]$Installer = "",
  [string]$Name = "Cutline",
  [int]$DemoSeconds = 6,
  [int]$MaxInstallSeconds = 300,
  [string]$Out = "cutline_shots"
)

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public class CutNative {
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint flags, int dx, int dy, uint data, UIntPtr extra);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int n);
  delegate bool EnumProc(IntPtr h, IntPtr l);
  public struct RECT { public int L, T, R, B; }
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
New-Item -ItemType Directory $Out -Force | Out-Null
$scr = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
"SCREEN: $($scr.Width)x$($scr.Height)"

# Photographs part of the screen, saves it and prints it (scaled down by $Shrink to keep the log small).
function Grab([string]$Label, [int]$X, [int]$Y, [int]$W, [int]$H, [double]$Shrink = 1.0) {
  $X = [Math]::Max(0, $X); $Y = [Math]::Max(0, $Y)
  $W = [Math]::Min($scr.Width - $X, $W); $H = [Math]::Min($scr.Height - $Y, $H)
  if ($W -le 0 -or $H -le 0) { "COULD NOT PHOTOGRAPH ${Label}: nothing on screen there"; return }
  $img = New-Object System.Drawing.Bitmap $W, $H
  $g = [System.Drawing.Graphics]::FromImage($img)
  $g.CopyFromScreen($X, $Y, 0, 0, (New-Object System.Drawing.Size $W, $H))
  $file = Join-Path (Resolve-Path $Out) "$Label.png"
  $img.Save($file)
  $show = $file
  if ($Shrink -lt 1.0) {
    $small = New-Object System.Drawing.Bitmap $img, ([int]($W * $Shrink)), ([int]($H * $Shrink))
    $show = Join-Path (Resolve-Path $Out) "$Label-small.png"
    $small.Save($show)
  }
  "${Label}: ${W}x${H} at $X,$Y"
  "CUTLINE_${Label}_PNG_BASE64_START"; [Convert]::ToBase64String([IO.File]::ReadAllBytes($show)); "CUTLINE_${Label}_PNG_BASE64_END"
}

# Reads what the app has printed so far, even while it is still writing.
function ReadLog([string]$Path) {
  try {
    $fs = [IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite')
    $sr = New-Object IO.StreamReader($fs)
    $text = $sr.ReadToEnd(); $sr.Close(); $fs.Close()
    return ($text -split "`r?`n")
  } catch { return @() }
}

if ($Installer) {
  # ---------------------------------------------------------------- the installer
  $title = "Setup - $Name"
  $UW = 800; $UH = 480
  function WinRect {
    $h = [CutNative]::Find($title); $r = New-Object CutNative+RECT
    if ($h -ne [IntPtr]::Zero -and [CutNative]::GetWindowRect($h, [ref]$r)) { return $r }
    $r.L = [int](($scr.Width - $UW) / 2); $r.T = [int](($scr.Height - $UH) / 2); $r.R = $r.L + $UW; $r.B = $r.T + $UH
    return $r
  }
  function Shot([string]$Stage) { $r = WinRect; $m = 36; Grab "INSTALLER_$Stage" ($r.L - $m) ($r.T - $m) ($r.R - $r.L + 2 * $m) ($r.B - $r.T + 2 * $m) }
  function MoveTo($dx, $dy) { $r = WinRect; [CutNative]::SetCursorPos($r.L + $dx, $r.T + $dy) | Out-Null; Start-Sleep -Milliseconds 350 }
  function Click { [CutNative]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 60; [CutNative]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero) }

  $desk = [Environment]::GetFolderPath('Desktop')
  $shortcut = Join-Path $desk "$Name.lnk"
  Remove-Item $shortcut -ErrorAction SilentlyContinue
  $proc = Start-Process $Installer -PassThru
  $waited = 0
  while ($waited -lt 120) {
    $r = WinRect
    if (([CutNative]::Find($title) -ne [IntPtr]::Zero) -and ($r.B - $r.T) -ge ($UH - 4)) { break }
    Start-Sleep -Seconds 1; $waited += 1
  }
  "INSTALLER WINDOW READY AFTER: $waited s"
  Start-Sleep -Seconds 3
  $sh = New-Object -ComObject WScript.Shell
  $null = $sh.AppActivate($title)
  Start-Sleep -Seconds 1
  [CutNative]::SetCursorPos(5, 5) | Out-Null
  Shot "WELCOME"
  MoveTo 458 286; Shot "WELCOME_HOVER"
  Click
  Start-Sleep -Milliseconds 700
  Shot "INSTALLING"
  Start-Sleep -Milliseconds 1200
  Shot "INSTALLING_LATER"   # the film strip should have rolled on between these two
  $t = 0
  while ($t -lt $MaxInstallSeconds -and -not (Test-Path $shortcut)) { Start-Sleep -Seconds 1; $t += 1 }
  Start-Sleep -Seconds 5
  [CutNative]::SetCursorPos(5, 5) | Out-Null
  Shot "DONE"
  MoveTo 453 286; Shot "DONE_HOVER"
  MoveTo 520 60   # drag the window by an empty part of it
  [CutNative]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 300
  1..12 | ForEach-Object { [CutNative]::mouse_event(1, 6, 4, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 40 }
  [CutNative]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 400
  [CutNative]::SetCursorPos(5, 5) | Out-Null
  Shot "DRAGGED"
  MoveTo 453 286; Click   # Open Cutline
  Start-Sleep -Seconds 5
  "SETUP STILL RUNNING AFTER OPEN: $(-not $proc.HasExited)"
  "APP STARTED: $([bool](Get-Process $Name -ErrorAction SilentlyContinue))"
  "INSTALLED FILES PRESENT: $(Test-Path (Join-Path $env:LOCALAPPDATA "Programs\$Name\$Name.exe"))"
  "DESKTOP SHORTCUT: $(Test-Path $shortcut)"
  "START MENU SHORTCUT: $(Test-Path (Join-Path ([Environment]::GetFolderPath('Programs')) "$Name\$Name.lnk"))"
  Stop-Process -Name $Name -Force -ErrorAction SilentlyContinue
  if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
  Get-Process | Where-Object { $_.ProcessName -like "$Name-Setup*" } | Stop-Process -Force -ErrorAction SilentlyContinue
  exit 0
}

# -------------------------------------------------------------------- the app, one pass per size
$wanted = @("splash", "home_empty", "home", "working", "cancel", "done", "done_hover", "notquite", "checks",
            "settings", "teach", "error")
$bigOnly = @("home", "working", "done", "notquite", "settings")
$failed = $false
$pass = 0
foreach ($size in $Sizes) {
  $pass += 1
  $w, $h = $size -split "x"
  $big = [int]$w -ge 1600
  $x0 = 0; $y0 = 0
  if (-not $big) { $x0 = [int](($scr.Width - [int]$w) / 2); $y0 = [int](($scr.Height - [int]$h) / 3) }
  $homeDir = Join-Path $env:TEMP "cutline-shots-$pass"
  Remove-Item $homeDir -Recurse -Force -ErrorAction SilentlyContinue
  $env:CUTLINE_HOME = $homeDir
  $env:CUTLINE_DEMO = "1"
  $env:CUTLINE_DEMO_SECONDS = "$DemoSeconds"
  $env:CUTLINE_TOUR = "1"
  $env:CUTLINE_TOUR_HOLD = "2600"
  $env:CUTLINE_SPLASH_MS = "2600"
  $env:CUTLINE_SIZE = "${w}x${h}+${x0}+${y0}"
  $log = Join-Path (Resolve-Path $Out) "tour-$size.log"
  $err = Join-Path (Resolve-Path $Out) "tour-$size.err.log"
  "== $Name at $size"
  if ($Exe) {
    $proc = Start-Process $Exe -PassThru -RedirectStandardOutput $log -RedirectStandardError $err
  } else {
    $proc = Start-Process python -ArgumentList "-m", "toolkit.trailer" -PassThru -RedirectStandardOutput $log -RedirectStandardError $err
  }
  $seen = 0; $t0 = Get-Date; $ended = $false
  while (((Get-Date) - $t0).TotalSeconds -lt 240) {
    $lines = @(ReadLog $log)
    # the last piece is either empty or a line still being written: leave it for the next look
    for ($i = $seen; $i -lt $lines.Count - 1; $i++) {
      $line = $lines[$i]
      $seen = $i + 1
      if ($line -notmatch '^CUTLINE_TOUR ') { continue }
      "   $line"
      if ($line -match '^CUTLINE_TOUR end') { $ended = $true; break }
      if ($line -match '^CUTLINE_TOUR (\S+) x=(-?\d+) y=(-?\d+) w=(\d+) h=(\d+)') {
        $shot = $Matches[1]
        if ($wanted -notcontains $shot) { continue }
        if ($big -and $bigOnly -notcontains $shot) { continue }
        Start-Sleep -Milliseconds 250   # let the screen finish painting
        $label = ($shot.ToUpper()) -replace '[^A-Z0-9]', '_'
        if ($big) { $label = "BIG_$label" }
        Grab $label ([int]$Matches[2]) ([int]$Matches[3]) ([int]$Matches[4]) ([int]$Matches[5]) ($(if ($big) { 0.6 } else { 1.0 }))
      }
    }
    if ($ended) { break }
    if ($proc.HasExited -and $seen -ge (@(ReadLog $log)).Count - 1) { break }
    Start-Sleep -Milliseconds 150
  }
  if (-not $ended) {
    $failed = $true
    "THE TOUR AT $size DID NOT FINISH. What the app printed:"
    Get-Content $log -ErrorAction SilentlyContinue | Select-Object -Last 40
    Get-Content $err -ErrorAction SilentlyContinue | Select-Object -Last 60
  }
  Start-Sleep -Seconds 3
  if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
  Get-Process | Where-Object { $_.ProcessName -eq $Name } | Stop-Process -Force -ErrorAction SilentlyContinue
  $errText = Get-Content $err -Raw -ErrorAction SilentlyContinue
  if ($errText -match 'Traceback') { "PYTHON ERRORS AT ${size}:"; $errText }
}
if ($failed) { exit 1 }
exit 0
