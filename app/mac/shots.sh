#!/bin/bash
# Pictures of the built Mac app, printed into the build log (base64 between NAME_PNG_BASE64_START/END).
# usage: shots.sh dist/Scriptline.app
APP=${1:-dist/Scriptline.app}
BIN="$APP/Contents/MacOS/Scriptline"
mkdir -p shots
system_profiler SPDisplaysDataType | grep -i "resolution" || true

show() {  # show NAME file : print a picture into the log, at most 1400 wide
  if [ -s "$2" ]; then
    sips -Z 1400 "$2" --out "shots/$1.png" > /dev/null 2>&1 || cp "$2" "shots/$1.png"
    echo "$1_PNG_BASE64_START"; base64 -i "shots/$1.png"; echo; echo "$1_PNG_BASE64_END"
  else
    echo "NO PICTURE $1"
  fi
}

# 1. The very first start: the opening card, then "Choose your AI".
"$BIN" > app_first.txt 2>&1 &
sleep 3;  screencapture -x full_opening.png
sleep 32; screencapture -x full_first.png
pkill -x Scriptline; sleep 3
echo "FIRST START OUTPUT:"; tail -20 app_first.txt
show MACOPENING full_opening.png
show MACFIRST full_first.png

# 2. Each page, with the Mac's own title bar (the whole screen is photographed).
for page in subtitles scripts settings; do
  TOOLKIT_GUI_SHOT="$PWD/inner_$page.png" TOOLKIT_GUI_SHOT_MS=16000 TOOLKIT_GUI_PAGE=$page \
    TOOLKIT_GUI_SIZE=1280x800+120+70 "$BIN" > "app_$page.txt" 2>&1 &
  sleep 11; screencapture -x "full_$page.png"
  sleep 8; pkill -x Scriptline; sleep 2
  tail -5 "app_$page.txt"
  show "MAC$(echo $page | tr a-z A-Z)" "full_$page.png"
done
exit 0
