#!/bin/bash
set -euo pipefail
umask 077
dir="$RUNNER_TEMP/sparkle"
app=dist/RavenStrike-GS.app
trap 'rm -f "$dir/auth.p8"' EXIT
printf %s "$ASC_KEY_BASE64" | base64 -D > "$dir/auth.p8"
auth=(--key "$dir/auth.p8" --key-id "$ASC_KEY_ID" --issuer "$ASC_ISSUER_ID")
case "$1" in
  submit)
    ditto -c -k --keepParent "$app" "$dir/submission.zip"
    xcrun notarytool submit "$dir/submission.zip" "${auth[@]}" --output-format json |
      python -c 'import json, sys, uuid; print(uuid.UUID(json.load(sys.stdin)["id"]))' > "$dir/submission.id"
    cat "$dir/submission.id"
    exit 0
    ;;
  finish)
    id=$(cat "$dir/submission.id")
    [[ "$id" =~ ^[a-f0-9-]{36}$ ]]
    xcrun notarytool wait "$id" "${auth[@]}" --timeout 60m
    xcrun notarytool info "$id" "${auth[@]}" --output-format json |
      python -c 'import json, sys; sys.exit(json.load(sys.stdin)["status"] != "Accepted")'
    ditto -x -k "$dir/submission.zip" dist
    codesign --verify --deep --strict "$app"
    ;;
  *) exit 2 ;;
esac
xcrun stapler staple "$app"
xcrun stapler validate "$app"
spctl --assess --type execute --verbose "$app"
bash tools/macos/archive.sh "$app"
