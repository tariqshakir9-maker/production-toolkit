#!/bin/bash
# Attaches a Clearline file to its GitHub release (clearline-vX.Y.Z), then makes the newest Scriptline
# release (a plain vX.Y.Z tag) the repository's "latest" again, so Scriptline's always-latest download
# links (releases/latest/download/Scriptline-Setup.exe and Scriptline-Mac.dmg) keep working.
# Used by clearline-windows.yml and clearline-mac-build.yml. Needs GH_TOKEN with contents: write.
#
#   bash app/clearline_release.sh <tag> [file]      (no file: only put Scriptline back as latest)
set -u
TAG=$1
FILE=${2:-}
REPO=${GITHUB_REPOSITORY:?}

if [ -n "$FILE" ]; then
  # The release may already exist (made on the GitHub website, or by the other platform's build): then just attach.
  # --latest=false: a Clearline release is never the repository's "latest" (that stays Scriptline).
  ok=0
  for try in 1 2 3; do
    if gh release view "$TAG" --repo "$REPO" > /dev/null 2>&1; then
      gh release upload "$TAG" "$FILE" --clobber --repo "$REPO" && ok=1 && break
    else
      gh release create "$TAG" "$FILE" --repo "$REPO" --latest=false --title "Clearline ${TAG#clearline-}" \
        --notes "Windows: Clearline-Setup.exe. Mac (Apple chip): Clearline-Mac.dmg. See INSTALL.md (Clearline)." \
        && ok=1 && break
    fi
    sleep $((try * 10))   # both builds may make the release at the same moment: look again
  done
  [ $ok -eq 1 ] || { echo "COULD NOT ATTACH $FILE TO $TAG"; exit 1; }
  echo "ATTACHED $FILE TO $TAG"
fi

# The newest published Scriptline release: tag v<digits>..., not a draft or pre-release.
ID=$(gh api "repos/$REPO/releases?per_page=100" --jq \
  '[.[] | select(.draft == false and .prerelease == false and (.tag_name | test("^v[0-9]")))] | sort_by(.published_at) | last | .id // empty')
if [ -z "$ID" ]; then
  echo "NO SCRIPTLINE RELEASE FOUND: nothing to put back as latest"
  exit 0
fi
gh api -X PATCH "repos/$REPO/releases/$ID" -f make_latest=true --jq '"LATEST RELEASE IS NOW: " + .tag_name' \
  || { echo "COULD NOT MAKE SCRIPTLINE LATEST AGAIN"; exit 1; }
gh api "repos/$REPO/releases/latest" --jq '"CHECK: releases/latest -> " + .tag_name' || true
