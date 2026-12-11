# Starts the app from source on the build machine, lets it run its window "tour" (TOOLKIT_GUI_TOUR)
# and prints screenshots into the log, so the custom window frame can be checked without a PC.
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public class Native2 {
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint flags, int dx, int dy, uint data, UIntPtr extra);
}
"@
function Shot($name, $crop = $null) {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $img = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  $g = [System.Drawing.Graphics]::FromImage($img)
  $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  $small = New-Object System.Drawing.Bitmap $img, ([int]($b.Width * 0.6)), ([int]($b.Height * 0.6))
  $file = Join-Path $PWD "gui_$name.png"
  $small.Save($file)
  "SCREEN ${name}: $($b.Width)x$($b.Height)"
  "${name}_PNG_BASE64_START"; [Convert]::ToBase64String([IO.File]::ReadAllBytes($file)); "${name}_PNG_BASE64_END"
  if ($crop) {  # the window alone, full size (x, y, width, height), for showing the look
    $rect = New-Object System.Drawing.Rectangle $crop[0], $crop[1], $crop[2], $crop[3]
    $file = Join-Path $PWD "gui_${name}_WINDOW.png"
    $img.Clone($rect, $img.PixelFormat).Save($file)
    "${name}WINDOW_PNG_BASE64_START"; [Convert]::ToBase64String([IO.File]::ReadAllBytes($file)); "${name}WINDOW_PNG_BASE64_END"
  }
}
$env:TOOLKIT_GUI_TOUR = "1"
$env:TOOLKIT_GUI_SPLASH_MS = "5000"
$env:TOOLKIT_GUI_SIZE = "1280x820+200+90"
$env:PYTHONUNBUFFERED = "1"
$p = Start-Process python -ArgumentList '-c', '"from toolkit import gui; gui.main()"' -PassThru -RedirectStandardOutput tour_out.txt -RedirectStandardError tour_err.txt
# the opening card first: the app says when it is up
1..120 | ForEach-Object { if (-not (Select-String -Path tour_out.txt -Pattern "TOUR splash" -Quiet -ErrorAction SilentlyContinue)) { Start-Sleep -Milliseconds 500 } }
Start-Sleep -Milliseconds 1800
Shot "SPLASH" @(640, 330, 640, 380)
# the clock starts when the app says its window is up (starting Python can take a few seconds)
1..120 | ForEach-Object { if (-not (Select-String -Path tour_out.txt -Pattern "TOUR started" -Quiet -ErrorAction SilentlyContinue)) { Start-Sleep -Milliseconds 500 } }
$t0 = Get-Date
function At($sec) { $wait = $sec - ((Get-Date) - $t0).TotalSeconds; if ($wait -gt 0) { Start-Sleep -Milliseconds ([int]($wait * 1000)) } }
At 3.5; Shot "NORMAL" @(200, 90, 1280, 820)
At 7; Shot "MAXIMISED"
At 11.8; Shot "MINIMISED"
At 15; Shot "RESTORED"
At 18.5; Shot "QUESTION" @(200, 90, 1280, 820)
# answer the question with the keyboard, then move the window by its title bar and resize it by its corner
(New-Object -ComObject WScript.Shell).SendKeys("{ESC}")
At 20.5
[Native2]::SetCursorPos(900, 108) | Out-Null; Start-Sleep -Milliseconds 300
[Native2]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 300
1..10 | ForEach-Object { [Native2]::SetCursorPos(900 + 12 * $_, 108 + 6 * $_) | Out-Null; [Native2]::mouse_event(1, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 40 }
[Native2]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 500
At 24.5
Shot "MOVED" @(320, 150, 1280, 820)
[Native2]::SetCursorPos(200 + 120 + 1280 - 4, 90 + 60 + 820 - 4) | Out-Null; Start-Sleep -Milliseconds 300
[Native2]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 300
1..10 | ForEach-Object { [Native2]::SetCursorPos(1596 + 14 * $_, 966 + 8 * $_) | Out-Null; [Native2]::mouse_event(1, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 40 }
[Native2]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 600
At 28.8
Shot "RESIZED"
# rest the mouse on the drop area: it lights up
[Native2]::SetCursorPos(820, 330) | Out-Null; [Native2]::mouse_event(1, 2, 2, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 900
Shot "HOT" @(320, 150, 1420, 900)
"APP STILL RUNNING: $(-not $p.HasExited)"
Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
"--- what the app printed"; Get-Content tour_out.txt -ErrorAction SilentlyContinue
"--- errors"; Get-Content tour_err.txt -ErrorAction SilentlyContinue
exit 0
