#!/bin/bash
set -euo pipefail
umask 077
dir="$RUNNER_TEMP/sparkle"
app=dist/RavenStrike-GS.app
trap 'rm -f "$dir/auth.p8"' EXIT
printf %s "$ASC_KEY_BASE64" | base64 -D > "$dir/auth.p8"
ditto -c -k --keepParent "$app" "$dir/submission.zip"
xcrun notarytool submit "$dir/submission.zip" --key "$dir/auth.p8" --key-id "$ASC_KEY_ID" \
    --issuer "$ASC_ISSUER_ID" --wait --timeout 20m
xcrun stapler staple "$app"
xcrun stapler validate "$app"
spctl --assess --type execute --verbose "$app"
bash tools/macos/archive.sh "$app"
