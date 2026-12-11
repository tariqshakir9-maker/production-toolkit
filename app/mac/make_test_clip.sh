#!/bin/bash
# Makes a 12-second test video with a spoken English line and one shot change (the Mac's own voice).
set -e
OUT=${1:-test_clip.mp4}
say -r 150 -o speech.aiff "Good evening. Are you ready for the launch? Of course I am. We have ten minutes left, so let's go."
ffmpeg -loglevel error -y -f lavfi -i "color=c=navy:s=640x360:d=6:r=24" -f lavfi -i "color=c=darkred:s=640x360:d=6:r=24" \
  -i speech.aiff -filter_complex "[0:v][1:v]concat=n=2:v=1[v];[2:a]adelay=1000|1000,apad[a]" \
  -map "[v]" -map "[a]" -t 12 -c:v libx264 -pix_fmt yuv420p -c:a aac "$OUT"
