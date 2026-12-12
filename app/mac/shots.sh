#!/bin/bash
# Pictures of the built Mac app, printed into the build log (base64 between NAME_PNG_BASE64_START/END).
# Each window is photographed by itself, so it is whole even where the build machine's screen is small.
# usage: shots.sh dist/Scriptline.app
APP=${1:-dist/Scriptline.app}
BIN="$APP/Contents/MacOS/Scriptline"
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p shots
system_profiler SPDisplaysDataType | grep -i -E "resolution|retina" || true
swiftc -O -o /tmp/windows "$HERE/windows.swift" 2>&1 | tail -3 || true

show() {  # show NAME file : print a picture into the log, at most 1600 wide
  if [ -s "$2" ]; then
    sips -Z 1600 "$2" --out "shots/$1.png" > /dev/null 2>&1 || cp "$2" "shots/$1.png"
    echo "$1_PNG_BASE64_START"; base64 -i "shots/$1.png"; echo; echo "$1_PNG_BASE64_END"
  else
    echo "NO PICTURE $1"
  fi
}

window() {  # window NAME which : photograph the app's which-th biggest window (1 = the main one)
  local line id
  line=$(/tmp/windows Scriptline 2>/dev/null | sed -n "${2}p")
  id=${line%% *}
  echo "WINDOW $1: ${line:-none}"
  if [ -n "$id" ]; then screencapture -x -o -l "$id" "win_$1.png" && show "$1" "win_$1.png"; else echo "NO PICTURE $1"; fi
}

# 1. The very first start: the opening card, then "Choose your AI" over the main window.
"$BIN" > app_first.txt 2>&1 &
sleep 3;  screencapture -x full_opening.png; show MACOPENING full_opening.png
sleep 32; screencapture -x full_first.png
window MACFIRSTMAIN 1
window MACFIRSTCHOOSE 2
pkill -x Scriptline; sleep 3
echo "FIRST START OUTPUT:"; tail -20 app_first.txt
show MACFIRST full_first.png

# 2. Each page, with the Mac's own title bar.
for page in subtitles scripts settings; do
  TOOLKIT_GUI_SHOT="$PWD/inner_$page.png" TOOLKIT_GUI_SHOT_MS=18000 TOOLKIT_GUI_PAGE=$page \
    TOOLKIT_GUI_SIZE=1280x800+0+30 "$BIN" > "app_$page.txt" 2>&1 &
  sleep 11
  window "MAC$(echo $page | tr a-z A-Z)" 1
  sleep 9; pkill -x Scriptline; sleep 2
  tail -5 "app_$page.txt"
done
exit 0
