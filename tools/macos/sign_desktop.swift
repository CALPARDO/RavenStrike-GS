import CryptoKit
import Foundation

let file = URL(fileURLWithPath: "desktop-updates.json")
let message = try Data(contentsOf: file)
let seed = Data(base64Encoded: ProcessInfo.processInfo.environment["SPARKLE_PRIVATE_KEY"]!)!
let key = try Curve25519.Signing.PrivateKey(rawRepresentation: seed)
let signature = try key.signature(for: message)
guard key.publicKey.isValidSignature(signature, for: message) else { exit(1) }
let envelope = ["signed": (signature + message).base64EncodedString()]
try JSONEncoder().encode(envelope).write(to: file, options: .atomic)
