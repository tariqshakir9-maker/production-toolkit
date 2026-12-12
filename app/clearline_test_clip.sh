#!/bin/bash
# Puts Clearline's test clip where the build wants it: four seconds of the film "Tears of Steel"
# ((CC) Blender Foundation | mango.blender.org, CC BY 3.0; see app/clearline_sample/CREDITS.txt), made
# small and a little rough so the clean-up has something to find, with its sound (it must come through
# to the finished file). usage: clearline_test_clip.sh tears_of_steel_lab.mp4
set -e
OUT=${1:-tears_of_steel_lab.mp4}
cp "$(dirname "$0")/clearline_sample/tears_of_steel_lab.mp4" "$OUT"
ls -la "$OUT"
