#!/bin/bash
# Called only on ephemeral macOS runners for stable release tags.
set -euo pipefail
umask 077
dir="$RUNNER_TEMP/sparkle"
keychain="$dir/signing.keychain-db"
password=$(openssl rand -hex 24)
trap 'rm -f "$dir/developer.p12"' EXIT
printf %s "$MAC_CERT_P12_BASE64" | base64 -D > "$dir/developer.p12"
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 3600 "$keychain"
security unlock-keychain -p "$password" "$keychain"
security import "$dir/developer.p12" -k "$keychain" -P "$MAC_CERT_PASSWORD" -T /usr/bin/codesign
security set-key-partition-list -S apple-tool:,apple: -s -k "$password" "$keychain" >/dev/null
security list-keychains -d user -s "$keychain"
find_identity() {
    security find-identity -v -p codesigning "$keychain" | awk '/Developer ID Application:/{print $2}'
}
identity=$(find_identity)
if [[ -z "$identity" ]]; then
    # Some runner images lack the intermediate. Keep standard macOS trust evaluation.
    curl -fsSL --retry 3 https://www.apple.com/certificateauthority/DeveloperIDG2CA.cer -o "$dir/g2.cer"
    echo "f16cd3c54c7f83cea4bf1a3e6a0819c8aaa8e4a1528fd144715f350643d2df3a  $dir/g2.cer" | shasum -a 256 -c -
    security import "$dir/g2.cer" -k "$keychain"
    identity=$(find_identity)
fi
if ! [[ "$identity" =~ ^[0-9A-Fa-f]{40}$ ]]; then
    security find-certificate -a -Z "$keychain" | grep -Eo 'Developer ID (Application|Installer):|Apple (Development|Distribution):|Mac Developer:|3rd Party Mac Developer Application:' | sort -u || true
    security find-identity -p codesigning "$keychain" | awk '/identities found/{print $1,"identities"} /CSSMERR_/ {print $NF}'
    echo "Expected one valid Developer ID Application certificate with private key"
    exit 1
fi
echo "MAC_SIGN_IDENTITY=$identity" >> "$GITHUB_ENV"
