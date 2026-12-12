#!/bin/bash
# Opens Clearline's disk image the way a person does, photographs its window, copies the app out of it,
# marks the copy as "downloaded from the internet" and runs its self-test on the test clip.
# usage: clearline_dmg_check.sh Clearline-Mac.dmg tears_of_steel_lab.mp4
set -e
DMG=$1
CLIP=${2:-tears_of_steel_lab.mp4}
mkdir -p shots
hdiutil attach "$DMG" -noautoopen | tee attach.txt
VOL=$(grep -o '/Volumes/.*' attach.txt | head -1)
echo "DISK IMAGE OPENED AT: $VOL"
ls -la "$VOL"
open "$VOL" || true
sleep 6
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -x /tmp/windows ] || swiftc -O -o /tmp/windows "$HERE/../mac/windows.swift" 2>&1 | tail -3 || true
WIN=$(/tmp/windows Finder 2>/dev/null | head -1); echo "DISK IMAGE WINDOW: ${WIN:-none}"
# the window by itself; the whole screen if that cannot be had
{ [ -n "${WIN%% *}" ] && screencapture -x -l "${WIN%% *}" full_dmg.png; } || screencapture -x full_dmg.png || true
if [ -s full_dmg.png ]; then
  sips -Z 1400 full_dmg.png --out shots/MACDMG.png > /dev/null 2>&1 || cp full_dmg.png shots/MACDMG.png
  echo "CLEARLINE_MACDMG_PNG_BASE64_START"; base64 -i shots/MACDMG.png; echo; echo "CLEARLINE_MACDMG_PNG_BASE64_END"
fi
rm -rf "$HOME/ClearlineCheck" && mkdir -p "$HOME/ClearlineCheck"
cp -R "$VOL/Clearline.app" "$HOME/ClearlineCheck/"
hdiutil detach "$VOL" || true
APP="$HOME/ClearlineCheck/Clearline.app"
# what a browser download does to the app: the Mac then asks before opening it the first time
xattr -r -w com.apple.quarantine "0083;$(printf '%x' "$(date +%s)");Safari;" "$APP" || true
echo "WHAT THE MAC SAYS ABOUT THE APP (expected: rejected, because it has no Apple Developer ID):"
spctl --assess --type execute -vv "$APP" 2>&1 || true
codesign --verify --deep --strict "$APP" && echo "APP SEAL: OK"
code=0
env -i HOME="$HOME" PATH=/usr/bin:/bin:/usr/sbin:/sbin TMPDIR="$TMPDIR" CLEARLINE_HOME="$PWD/dmg_home" \
  "$APP/Contents/MacOS/Clearline" --selftest "$CLIP" dmg_selftest_out dmg_selftest_log.txt || code=$?
tail -8 dmg_selftest_log.txt || true
[ $code -eq 0 ] && echo "APP FROM THE DISK IMAGE RUNS: True" || echo "APP FROM THE DISK IMAGE RUNS: False"
exit $code
