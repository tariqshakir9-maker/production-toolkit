# Pictures of Clearline's window on a real Windows machine, printed into the build log as base64
# between CLEARLINE_<NAME>_PNG_BASE64_START / _END lines (a cloud session reads them from the job log).
#
# Each picture is one run of the app with the window's own test hooks (clearline/gui.py):
#   CLEARLINE_GUI_SHOT=<png>        save a picture of the window after CLEARLINE_GUI_SHOT_MS, then close
#   CLEARLINE_GUI_PAGE=<page>       open on upscale | results | settings
#   CLEARLINE_GUI_FILE=<clip>       drop this clip on the window first (the app thinks about it)
#   CLEARLINE_GUI_DEMO=<clip>       ... and press "Make it 4K" (to see the progress)
#   CLEARLINE_GUI_STATE=results     show the results card (from a sample result); =running: progress part way
#   CLEARLINE_GUI_DIALOG=notquite   open the "Not quite" pop-up over it
#   CLEARLINE_GUI_ADJUST=1          open the "Adjust" settings;  CLEARLINE_GUI_TOAST=1: the "learned" card
#   CLEARLINE_GUI_SIZE=WxH+X+Y      the window's size and place
#   CLEARLINE_GUI_SPLASH_SHOT=<png> save a picture of the opening card
#
#   clearline_shots.ps1 -App dist\Clearline\Clearline.exe -Clip tears_of_steel_lab.mp4      (the built app)
#   clearline_shots.ps1 -Source -Clip tears_of_steel_lab.mp4                                 (from source, with python)
param([string]$App = "dist\Clearline\Clearline.exe", [switch]$Source, [string]$Clip = "tears_of_steel_lab.mp4",
      [string]$Only = "")

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$Clip = (Resolve-Path $Clip -ErrorAction SilentlyContinue).Path
$home_ = Join-Path $PWD "clearline_shots_home"          # a settings folder of its own: a first start
Remove-Item $home_ -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $home_ -Force | Out-Null
$hooks = "CLEARLINE_GUI_SHOT", "CLEARLINE_GUI_SHOT_MS", "CLEARLINE_GUI_PAGE", "CLEARLINE_GUI_FILE", "CLEARLINE_GUI_DEMO",
         "CLEARLINE_GUI_STATE", "CLEARLINE_GUI_DIALOG", "CLEARLINE_GUI_SPLASH_SHOT", "CLEARLINE_GUI_SPLASH",
         "CLEARLINE_GUI_ADJUST", "CLEARLINE_GUI_TOAST", "CLEARLINE_GUI_SIZE"

function Print($name, $file) {
  if ((Test-Path $file) -and ((Get-Item $file).Length -gt 0)) {
    "CLEARLINE_${name}_PNG_BASE64_START"; [Convert]::ToBase64String([IO.File]::ReadAllBytes($file)); "CLEARLINE_${name}_PNG_BASE64_END"
  } else {
    "NO PICTURE $name"
  }
}

function Screen($file) {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $img = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  $g = [System.Drawing.Graphics]::FromImage($img)
  $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  $small = New-Object System.Drawing.Bitmap $img, ([int]($b.Width * 0.6)), ([int]($b.Height * 0.6))
  $small.Save($file)
}

$script:Missing = ""
$script:Errors = ""
# One run of the app: set the hooks, start it, wait for it to photograph itself and close.
function Run($name, [hashtable]$set, [int]$ms) {
  if ($Only -and ($Only -split ',') -notcontains $name) { return }
  foreach ($k in $hooks) { Remove-Item "Env:$k" -ErrorAction SilentlyContinue }
  $file = Join-Path $PWD "clearline_gui_$name.png"
  Remove-Item $file -ErrorAction SilentlyContinue
  $env:CLEARLINE_HOME = $home_
  $env:CLEARLINE_GUI_SHOT = $file
  $env:CLEARLINE_GUI_SHOT_MS = "$ms"
  $env:CLEARLINE_GUI_SIZE = "1280x820+200+90"
  foreach ($k in $set.Keys) { Set-Item "Env:$k" $set[$k] }
  $out = Join-Path $PWD "clearline_gui_$name.out.txt"; $err = Join-Path $PWD "clearline_gui_$name.err.txt"
  $t0 = Get-Date
  if ($Source) {
    $p = Start-Process python -ArgumentList '-m', 'clearline', 'gui' -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
  } else {
    $p = Start-Process $App -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
  }
  $null = $p.Handle                                 # keeps the exit code readable after it closes
  $limit = [int]($ms / 1000) + 90                  # starting a big app the first time can be slow
  if (-not $p.WaitForExit($limit * 1000)) {
    "APP $name DID NOT CLOSE BY ITSELF AFTER $limit s: photographing the whole screen instead"
    Screen (Join-Path $PWD "clearline_gui_${name}_SCREEN.png")
    Print "${name}SCREEN" (Join-Path $PWD "clearline_gui_${name}_SCREEN.png")
    Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
  }
  "APP ${name}: $([int]((Get-Date) - $t0).TotalSeconds) s, exit code $($p.ExitCode)"
  Print $name $file
  if (-not (Test-Path $file)) { $script:Missing += " $name" }
  if ($set.ContainsKey("CLEARLINE_GUI_SPLASH_SHOT")) { Print "SPLASH" $set["CLEARLINE_GUI_SPLASH_SHOT"] }
  $o = Get-Content $out -ErrorAction SilentlyContinue; if ($o) { "--- what it printed"; $o | Select-Object -Last 25 }
  $e = Get-Content $err -ErrorAction SilentlyContinue; if ($e) { "--- errors"; $e | Select-Object -Last 25 }
  if (($o + $e) -match "Traceback") { $script:Errors += " $name" }
  foreach ($k in $hooks) { Remove-Item "Env:$k" -ErrorAction SilentlyContinue }
}

Run "START" @{ CLEARLINE_GUI_SPLASH = "1"; CLEARLINE_GUI_SPLASH_SHOT = (Join-Path $PWD "clearline_gui_SPLASH.png") } 6000
Run "UPSCALE" @{ CLEARLINE_GUI_PAGE = "upscale" } 4000
if ($Clip) {
  Run "THINK" @{ CLEARLINE_GUI_FILE = $Clip } 25000
  Run "ADJUST" @{ CLEARLINE_GUI_FILE = $Clip; CLEARLINE_GUI_ADJUST = "1" } 25000
  Run "WORKING" @{ CLEARLINE_GUI_DEMO = $Clip } 40000
  Run "RUNNING" @{ CLEARLINE_GUI_FILE = $Clip; CLEARLINE_GUI_STATE = "running" } 25000
} else {
  "NO TEST CLIP: skipping THINK and WORKING"
}
if ($Clip) {   # the finished card of the clip that was read, so the pictures agree with each other
  Run "RESULTS" @{ CLEARLINE_GUI_FILE = $Clip; CLEARLINE_GUI_STATE = "results" } 25000
  Run "NOTQUITE" @{ CLEARLINE_GUI_FILE = $Clip; CLEARLINE_GUI_STATE = "results"; CLEARLINE_GUI_DIALOG = "notquite" } 26000
} else {
  Run "RESULTS" @{ CLEARLINE_GUI_STATE = "results" } 6000
  Run "NOTQUITE" @{ CLEARLINE_GUI_STATE = "results"; CLEARLINE_GUI_DIALOG = "notquite" } 7000
}
Run "TOAST" @{ CLEARLINE_GUI_TOAST = "1" } 5000
Run "HISTORY" @{ CLEARLINE_GUI_PAGE = "results" } 5000
Run "SETTINGS" @{ CLEARLINE_GUI_PAGE = "settings" } 5000
"--- what the app wrote in its settings folder"
Get-ChildItem -Recurse $home_ -ErrorAction SilentlyContinue | Select-Object FullName, Length | Format-Table -AutoSize | Out-String -Width 200
Get-Content (Join-Path $home_ "last_error.txt") -ErrorAction SilentlyContinue
if ($script:Errors) {    # the app printed an error of its own (see "Traceback" above)
  "THE APP REPORTED AN ERROR IN:$($script:Errors)"
  exit 1
}
if ($script:Missing) {   # an app that cannot show and photograph its window is a broken app, whatever else passed
  "NO PICTURE OF THE WINDOW IN:$($script:Missing)"
  exit 1
}
exit 0
