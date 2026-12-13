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
identity=$(security find-identity -v -p codesigning "$keychain" | awk '/Developer ID Application:/{print $2}')
[[ "$identity" =~ ^[0-9A-Fa-f]{40}$ ]] || { echo 'Expected one Developer ID Application identity'; exit 1; }
echo "MAC_SIGN_IDENTITY=$identity" >> "$GITHUB_ENV"
