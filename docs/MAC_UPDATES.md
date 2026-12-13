# Mac updates

Install the first signed Apple silicon release from [GitHub Releases](https://github.com/CALPARDO/RavenStrike-GS/releases). Expand the Mac ZIP and move RavenStrike-GS.app into Applications before opening it. Existing unsigned downloads need this one manual replacement.

While the app is open, Sparkle checks about every four hours. A staged update installs on normal quit. Disconnect the radio to restart sooner with **Update ready**. Under **Help**, use **Check for Updates**, **Release Notes** or **Check and Download Automatically**. Turning off future checks leaves an already staged update in place. No background agent runs checks while the GS is closed.

## Release setup

Use a Mac with an active Apple Developer Program membership, an exported Developer ID Application certificate and private key in a password-protected P12, and an App Store Connect team API key with notarization access. Keep the keys outside the checkout. Protect version tags and restrict release access to trusted maintainers.

Apple requires the [Account Holder](https://developer.apple.com/help/account/certificates/create-developer-id-certificates) for the exportable certificate. Confirm the paid team in Xcode. In Keychain Access, open My Certificates and check whether a valid Developer ID Application entry already expands to a private key. Export that entry with its private key as a password-protected P12. For a new certificate, use Xcode → Settings → Accounts → Manage Certificates or have the Account Holder issue it using a [CSR from the signing Mac](https://developer.apple.com/help/account/certificates/create-a-certificate-signing-request/). Install the returned certificate on the Mac that made the request. Keep the private key on the signing Mac until it is securely exported for CI.

For the [team API key](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api), use Users and Access → Integrations → App Store Connect API → Team Keys. The Account Holder or Admin can generate a key with Developer access. Record its issuer and key ID and save the P8 when Apple offers the one-time download.

Run these commands in a private terminal with GitHub CLI authenticated as a repository administrator. Adjust the two local key paths first. The interactive prompts take the P12 password, API key ID and API issuer ID respectively.

```bash
repo=CALPARDO/RavenStrike-GS
base64 < "$HOME/Keys/developer.p12" | gh secret set MAC_CERT_P12_BASE64 -R "$repo"
gh secret set MAC_CERT_PASSWORD -R "$repo"
base64 < "$HOME/Keys/AuthKey.p8" | gh secret set ASC_KEY_BASE64 -R "$repo"
gh secret set ASC_KEY_ID -R "$repo"
gh secret set ASC_ISSUER_ID -R "$repo"
```

Use [Sparkle 2.10.1](https://github.com/sparkle-project/Sparkle/releases/tag/2.10.1) from a trusted Mac. From the unpacked SDK directory, create a dedicated key once and retain a secure backup. The release job expects the current 32-byte seed format. Keep the same key across releases.

```bash
(
  set -eu
  umask 077
  dir=$(mktemp -d)
  trap 'rm -f "$dir/key"; rmdir "$dir"' EXIT
  bin/generate_keys --account ravenstrike-gs
  bin/generate_keys --account ravenstrike-gs -x "$dir/key"
  gh secret set SPARKLE_PRIVATE_KEY -R CALPARDO/RavenStrike-GS < "$dir/key"
  gh variable set SPARKLE_PUBLIC_KEY -R CALPARDO/RavenStrike-GS \
    --body "$(bin/generate_keys --account ravenstrike-gs -p)"
)
```

## Release verification

Before publishing, run Desktop builds manually on a reviewed branch with **Sign and notarize a Mac build for verification** selected. This produces a v0.0.1 rehearsal artifact without a GitHub release. The test feed in the ordinary branch workflow uses temporary keys, a local server and isolated copies of the actual GS. It never publishes a feed or embeds the probe into the uploaded app.

Push increasing stable tags of the form `v1.2.3`. The workflow requires working signing credentials on version tags. Branch builds remain development artifacts. Each stable release must include the Mac ZIP and signed appcast.xml since installed apps read the latest release feed.

1. Install release A in Applications. Check Gatekeeper accepts it without a Terminal override. Open the app offline and verify the console and recordings work.
2. Publish release B. On A, confirm background download and the header indicator. With a bench radio connected, verify restart is unavailable and the heartbeat continues. Disconnect, decline restart and quit normally.
3. Reopen and verify the new build ID, saved settings and recordings. Test manual **Check for Updates** and immediate restart on a subsequent release. Verify a damaged archive is rejected in an isolated test feed.

This flow targets Apple silicon. Windows and Linux still use manual downloads. Keep the previous signed ZIP available for manual recovery.

[Apple Developer ID](https://developer.apple.com/developer-id/) · [Sparkle setup](https://sparkle-project.org/documentation/) · [Sparkle settings](https://sparkle-project.org/documentation/customization/)
