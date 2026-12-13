#!/bin/bash
set -euo pipefail
umask 077
dir="$RUNNER_TEMP/sparkle"
app=dist/RavenStrike-GS.app
trap 'rm -f "$dir/auth.p8"' EXIT
printf %s "$ASC_KEY_BASE64" | base64 -D > "$dir/auth.p8"
# Verify the exported Sparkle seed belongs to the embedded public key.
swift -e '
import Foundation
import CryptoKit
let env = ProcessInfo.processInfo.environment
let seed = Data(base64Encoded: env["SPARKLE_PRIVATE_KEY"]!)!
let key = try Curve25519.Signing.PrivateKey(rawRepresentation: seed)
guard key.publicKey.rawRepresentation.base64EncodedString() == env["SPARKLE_PUBLIC_KEY"] else { exit(1) }
'
archive=RavenStrike-GS-macos-arm64.zip
ditto -c -k --keepParent "$app" "$dir/submission.zip"
xcrun notarytool submit "$dir/submission.zip" --key "$dir/auth.p8" --key-id "$ASC_KEY_ID" \
    --issuer "$ASC_ISSUER_ID" --wait --timeout 20m
xcrun stapler staple "$app"
xcrun stapler validate "$app"
spctl --assess --type execute --verbose "$app"
ditto -c -k --keepParent "$app" "$archive"
sparkle_sign() { printf '%s\n' "$SPARKLE_PRIVATE_KEY" | "$dir/bin/sign_update" --ed-key-file - "$@"; }
signature=$(sparkle_sign -p "$archive")
sparkle_sign --verify "$archive" "$signature"
python tools/macos/release.py feed "$signature"
sparkle_sign appcast.xml
sparkle_sign --verify appcast.xml
