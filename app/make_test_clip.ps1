# Makes a 12-second test video with a spoken English line and one shot change.
param([string]$Out = "test_clip.mp4")
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.Rate = -1
$s.SetOutputToWaveFile("$PWD\speech.wav")
$s.Speak("Good evening. Are you ready for the launch? Of course I am. We have ten minutes left, so let's go.")
$s.Dispose()
ffmpeg -loglevel error -y -f lavfi -i "color=c=navy:s=640x360:d=6:r=24" -f lavfi -i "color=c=darkred:s=640x360:d=6:r=24" -i speech.wav -filter_complex "[0:v][1:v]concat=n=2:v=1[v];[2:a]adelay=1000|1000,apad[a]" -map "[v]" -map "[a]" -t 12 -c:v libx264 -pix_fmt yuv420p -c:a aac $Out
