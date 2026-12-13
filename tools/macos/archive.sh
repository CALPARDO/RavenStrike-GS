#!/bin/bash
set -euo pipefail
dir="$RUNNER_TEMP/sparkle"
app=$1
bash "$(dirname "$0")/check-key.sh"
archive=RavenStrike-GS-macos-arm64.zip
ditto -c -k --keepParent "$app" "$archive"
sparkle_sign() { printf '%s\n' "$SPARKLE_PRIVATE_KEY" | "$dir/bin/sign_update" --ed-key-file - "$@"; }
signature=$(sparkle_sign -p "$archive")
sparkle_sign --verify "$archive" "$signature"
python "$(dirname "$0")/release.py" feed "$signature"
sparkle_sign appcast.xml
sparkle_sign --verify appcast.xml
