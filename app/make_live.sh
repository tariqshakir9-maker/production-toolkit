#!/usr/bin/env bash
# Makes a published pre-release of Scriptline the live ("latest") version, without breaking the
# always-latest download links people already have.
#
#   bash app/make_live.sh v1.5.0              do it
#   bash app/make_live.sh v1.5.0 --rehearse   change nothing, say what would happen
#
# If the version has no Mac file yet (GitHub has been short of Mac build machines), the Mac file of
# the version that is live now is copied in first, and the release notes say so. When the real Mac
# build arrives later (the mac-app job replaces the copy by itself), run this once more and the
# note is taken off again. Nothing here ever makes a version live before it has both files.
set -euo pipefail

V="${1:?give a version, for example v1.5.0}"
REHEARSE=""
[ "${2:-}" = "--rehearse" ] && REHEARSE=1
[[ "$V" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Not a version: $V"; exit 1; }
R="${GITHUB_REPOSITORY:?}"
WIN="Scriptline-Setup.exe"
MAC="Scriptline-Mac.dmg"
tmp=$(mktemp -d)

say() {
  echo "$*"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$*" >> "$GITHUB_STEP_SUMMARY"; fi
}
stop() { say "STOPPED: $*"; exit 1; }
release() { gh api "repos/$R/releases/tags/$1"; }
# asset <release json> <file name>: that file's entry, or nothing
asset() { jq -c --arg n "$2" '[.assets[] | select(.name == $n and .state == "uploaded")][0] // empty' <<<"$1"; }
# same <asset> <asset>: the very same file (size, and sha256 where GitHub lists one for both)
same() {
  [ -n "$1" ] && [ -n "$2" ] || return 1
  [ "$(jq -r .size <<<"$1")" = "$(jq -r .size <<<"$2")" ] || return 1
  local a b
  a=$(jq -r '.digest // ""' <<<"$1")
  b=$(jq -r '.digest // ""' <<<"$2")
  [ -z "$a" ] || [ -z "$b" ] || [ "$a" = "$b" ]
}

new=$(release "$V")
id=$(jq -r .id <<<"$new")
[ "$(jq -r .draft <<<"$new")" = "false" ] || stop "$V is still a draft: publish it first."
[ -n "$(asset "$new" "$WIN")" ] || stop "$V has no $WIN yet: there is nothing to make live."
was_pre=$(jq -r .prerelease <<<"$new")
live=$(gh api "repos/$R/releases/latest")
L=$(jq -r .tag_name <<<"$live")
say "Before: $V is $([ "$was_pre" = "true" ] && echo "a pre-release" || echo "a full release"); the everyday links give $L."

body=$(jq -r '.body // ""' <<<"$new")
from=$(sed -n 's/.*<!-- mac-from:\(v[0-9.]*\) -->.*/\1/p' <<<"$body" | head -1)
mac=$(asset "$new" "$MAC")
copy=""   # 1 when the Mac file on $V is really an earlier version's

# 1. No Mac file yet: carry over the one people download today, so their link keeps working.
if [ -z "$mac" ]; then
  [ "$L" != "$V" ] || stop "$V is live but has no $MAC, and there is no earlier live version to copy one from."
  old=$(asset "$live" "$MAC")
  [ -n "$old" ] || stop "$L has no $MAC to carry over."
  gh api -H "Accept: application/octet-stream" "repos/$R/releases/assets/$(jq -r .id <<<"$old")" > "$tmp/$MAC"
  size=$(stat -c %s "$tmp/$MAC")
  [ "$size" = "$(jq -r .size <<<"$old")" ] || stop "The $L Mac file did not download whole ($size bytes)."
  want=$(jq -r '.digest // ""' <<<"$old")
  if [ -n "$want" ] && [ "sha256:$(sha256sum "$tmp/$MAC" | cut -d' ' -f1)" != "$want" ]; then
    stop "The downloaded $L Mac file is not the file GitHub lists."
  fi
  if [ -n "$REHEARSE" ]; then
    say "REHEARSAL, would: attach the $L Mac file to $V ($size bytes, downloaded and checked just now)."
  else
    gh release upload "$V" "$tmp/$MAC" --repo "$R"
    new=$(release "$V")
    mac=$(asset "$new" "$MAC")
    same "$mac" "$old" || stop "The Mac file now on $V is not the one that was sent."
    say "Attached the $L Mac file to $V."
  fi
  from="$L"
  copy=1
else
  # A Mac file is there. Is it an earlier version's (copied before by this job, or put there by hand)?
  if [ -z "$from" ] && [ "$L" != "$V" ] && same "$mac" "$(asset "$live" "$MAC")"; then from="$L"; fi
  if [ -n "$from" ] && same "$mac" "$(asset "$(release "$from")" "$MAC")"; then copy=1; fi
fi

# 2. The release notes say so while the Mac file is an earlier version's, and stop saying so after.
noted=$(grep -c 'mac-from:' <<<"$body" || true)
if [ -n "$copy" ] && [ "$noted" = "0" ]; then
  line="**Mac:** the Mac download on this page is still version ${from#v} for now. The ${V#v} Mac build replaces it here as soon as it is ready. Windows is ${V#v}. <!-- mac-from:$from -->"
  if [ -n "$REHEARSE" ]; then
    say "REHEARSAL, would: put this line at the top of the $V notes: $line"
  else
    printf '%s\n\n%s\n' "$line" "$body" > "$tmp/notes.md"
    gh api -X PATCH "repos/$R/releases/$id" -F body=@"$tmp/notes.md" > /dev/null
    say "The $V notes now say the Mac file is still ${from#v}."
  fi
elif [ -z "$copy" ] && [ "$noted" != "0" ]; then
  if [ -n "$REHEARSE" ]; then
    say "REHEARSAL, would: take the \"Mac is still ${from#v}\" line off the $V notes (the real Mac build is there)."
  else
    { grep -v 'mac-from:' <<<"$body" || true; } | sed '/./,$!d' > "$tmp/notes.md"
    gh api -X PATCH "repos/$R/releases/$id" -F body=@"$tmp/notes.md" > /dev/null
    say "The real $V Mac build is there: took the \"still ${from#v}\" line off the notes."
  fi
fi

# 3. Make it live, only now that both files are on it.
expect="$L"
if [ "$was_pre" = "true" ]; then
  if [ -n "$REHEARSE" ]; then
    say "REHEARSAL, would: make $V the live version in place of $L."
  else
    [ -n "$mac" ] || stop "$V has no Mac file: not making it live."
    gh api -X PATCH "repos/$R/releases/$id" -F prerelease=false -f make_latest=true > /dev/null
    say "Made $V the live version."
    expect="$V"
  fi
else
  say "$V is not a pre-release, so which version is live is left alone."
fi

# 4. The everyday links: each must lead to the expected version and really download.
link() {
  local url="https://github.com/$R/releases/latest/download/$1" to code
  to=$(curl -sI "$url" | tr -d '\r' | sed -n 's/^[Ll]ocation: //p' | head -1)
  # The first 100 bytes are asked for: the file store refuses a bare "does it exist" request.
  code=$(curl -sL -r 0-99 -o /dev/null -w '%{http_code}' "$url")
  [[ "$to" == *"/releases/download/$expect/$1" ]] && { [ "$code" = "206" ] || [ "$code" = "200" ]; }
}
for file in "$WIN" "$MAC"; do
  ok=""
  for _ in $(seq 1 12); do
    if link "$file"; then ok=1; break; fi
    sleep 5
  done
  [ -n "$ok" ] || stop "The everyday link for $file does not give $expect."
  say "Everyday link for $file gives $expect and downloads."
done
say "$([ -n "$REHEARSE" ] && echo "Rehearsal finished: nothing was changed." || echo "Done.")"
