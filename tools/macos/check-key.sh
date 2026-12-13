#!/bin/bash
set -euo pipefail
# Verify the exported Sparkle seed belongs to the embedded public key.
swift -e '
import Foundation
import CryptoKit
let env = ProcessInfo.processInfo.environment
let seed = Data(base64Encoded: env["SPARKLE_PRIVATE_KEY"]!)!
let key = try Curve25519.Signing.PrivateKey(rawRepresentation: seed)
guard key.publicKey.rawRepresentation.base64EncodedString() == env["SPARKLE_PUBLIC_KEY"] else { exit(1) }
'
