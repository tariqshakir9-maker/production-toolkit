#!/bin/bash
# Pictures of the built Clearline.app, printed into the build log (base64 between
# CLEARLINE_MAC<NAME>_PNG_BASE64_START/END). Each run uses the window's own test hooks (see
# app/clearline_shots.ps1 for the list); the window is photographed by itself, with the Mac's own
# title bar, a moment before the app takes its own picture and closes.
# usage: clearline_shots.sh dist/Clearline.app tears_of_steel_lab.mp4
APP=${1:-dist/Clearline.app}
CLIP=${2:-}
BIN="$APP/Contents/MacOS/Clearline"
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -n "$CLIP" ] && CLIP="$(cd "$(dirname "$CLIP")" && pwd)/$(basename "$CLIP")"
mkdir -p shots
SHOTS_HOME="$PWD/clearline_shots_home"; rm -rf "$SHOTS_HOME"; mkdir -p "$SHOTS_HOME"
system_profiler SPDisplaysDataType | grep -i -E "resolution|retina" || true
[ -x /tmp/windows ] || swiftc -O -o /tmp/windows "$HERE/../mac/windows.swift" 2>&1 | tail -3 || true

show() {  # show NAME file : print a picture into the log, at most 1600 wide
  if [ -s "$2" ]; then
    sips -Z 1600 "$2" --out "shots/$1.png" > /dev/null 2>&1 || cp "$2" "shots/$1.png"
    echo "CLEARLINE_$1_PNG_BASE64_START"; base64 -i "shots/$1.png"; echo; echo "CLEARLINE_$1_PNG_BASE64_END"
  else
    echo "NO PICTURE $1"
  fi
}

window() {  # window NAME : photograph Clearline's biggest window
  local line id
  line=$(/tmp/windows Clearline 2>/dev/null | head -1)
  id=${line%% *}
  echo "WINDOW $1: ${line:-none}"
  if [ -n "$id" ]; then screencapture -x -o -l "$id" "win_$1.png" && show "$1" "win_$1.png"; else return 1; fi
}

run() {  # run NAME MS [VAR=value ...] : one run of the app with these hooks
  local name=$1 ms=$2; shift 2
  local own="$PWD/inner_$name.png"
  rm -f "$own"
  env CLEARLINE_HOME="$SHOTS_HOME" CLEARLINE_GUI_SHOT="$own" CLEARLINE_GUI_SHOT_MS="$ms" \
    CLEARLINE_GUI_SIZE=1280x800+0+30 "$@" \
    "$BIN" > "app_$name.txt" 2>&1 &
  local pid=$! t0=$SECONDS
  sleep $(( ms / 1000 > 3 ? ms / 1000 - 2 : 2 ))
  window "MAC$name" || { MISSING="$MISSING $name"; screencapture -x "full_$name.png"; show "MAC${name}SCREEN" "full_$name.png"; }
  for _ in $(seq 1 90); do kill -0 $pid 2>/dev/null || break; sleep 1; done
  kill $pid 2>/dev/null; sleep 1; pkill -x Clearline 2>/dev/null
  echo "APP $name: $((SECONDS - t0)) s"
  [ -s "$own" ] && show "MAC${name}OWN" "$own"   # the app's own picture of itself (no Mac title bar)
  tail -8 "app_$name.txt"
  grep -q "Traceback" "app_$name.txt" && ERRORS="$ERRORS $name"
}

# the very first start: the opening card, then the window
"$BIN" > app_first.txt 2>&1 &
sleep 2.5; screencapture -x full_opening.png; show MACOPENING full_opening.png
MISSING=""
sleep 8; window MACFIRST || { MISSING="$MISSING FIRST"; screencapture -x full_first.png; show MACFIRSTSCREEN full_first.png; }
pkill -x Clearline; sleep 3
echo "FIRST START OUTPUT:"; tail -20 app_first.txt
ERRORS=""; grep -q "Traceback" app_first.txt && ERRORS=" FIRST"

run UPSCALE 6000 CLEARLINE_GUI_PAGE=upscale
if [ -n "$CLIP" ]; then
  run THINK 25000 CLEARLINE_GUI_FILE="$CLIP"
  run ADJUST 25000 CLEARLINE_GUI_FILE="$CLIP" CLEARLINE_GUI_ADJUST=1
  run WORKING 40000 CLEARLINE_GUI_DEMO="$CLIP"
  run RUNNING 25000 CLEARLINE_GUI_FILE="$CLIP" CLEARLINE_GUI_STATE=running
fi
if [ -n "$CLIP" ]; then   # the finished card of the clip that was read, so the pictures agree with each other
  run RESULTS 25000 CLEARLINE_GUI_FILE="$CLIP" CLEARLINE_GUI_STATE=results
  run NOTQUITE 26000 CLEARLINE_GUI_FILE="$CLIP" CLEARLINE_GUI_STATE=results CLEARLINE_GUI_DIALOG=notquite
else
  run RESULTS 7000 CLEARLINE_GUI_STATE=results
  run NOTQUITE 8000 CLEARLINE_GUI_STATE=results CLEARLINE_GUI_DIALOG=notquite
fi
run TOAST 6000 CLEARLINE_GUI_TOAST=1
run HISTORY 6000 CLEARLINE_GUI_PAGE=results
run SETTINGS 6000 CLEARLINE_GUI_PAGE=settings
cat "$SHOTS_HOME/last_error.txt" 2>/dev/null || true
if [ -n "$MISSING" ]; then   # an app whose window does not open is a broken app, whatever else passed
  echo "NO WINDOW IN:$MISSING"
  exit 1
fi
if [ -n "$ERRORS" ]; then    # the app printed an error of its own (see "Traceback" above)
  echo "THE APP REPORTED AN ERROR IN:$ERRORS"
  exit 1
fi
exit 0
