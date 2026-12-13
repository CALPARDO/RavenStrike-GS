#!/bin/bash
set -euo pipefail
dir="$RUNNER_TEMP/sparkle"
identity="$MAC_SIGN_IDENTITY"
app=dist/RavenStrike-GS.app
lib="$app/Contents/Frameworks"
fw="$lib/Sparkle.framework"
ditto "$dir/Sparkle.framework" "$fw"
cp "$dir/RavenUpdates.dylib" "$lib/"
cp "$dir/LICENSE" "$app/Contents/Resources/Sparkle-LICENSE.txt"
python tools/macos/release.py configure "$app/Contents/Info.plist"
sign() { codesign --force --timestamp --options runtime --sign "$identity" "$@"; }
for helper in "$fw"/Versions/B/XPCServices/*.xpc "$fw/Versions/B/Updater.app"; do
    sign --preserve-metadata=entitlements "$helper"
done
sign "$fw/Versions/B/Autoupdate"
sign "$fw"
sign "$lib/RavenUpdates.dylib"
sign "$app"
codesign --verify --deep --strict --verbose=2 "$app"
