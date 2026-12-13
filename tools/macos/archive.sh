#!/bin/bash
set -euo pipefail
dir="$RUNNER_TEMP/sparkle"
app=$1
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
ditto -c -k --keepParent "$app" "$archive"
sparkle_sign() { printf '%s\n' "$SPARKLE_PRIVATE_KEY" | "$dir/bin/sign_update" --ed-key-file - "$@"; }
signature=$(sparkle_sign -p "$archive")
sparkle_sign --verify "$archive" "$signature"
python "$(dirname "$0")/release.py" feed "$signature"
sparkle_sign appcast.xml
sparkle_sign --verify appcast.xml
