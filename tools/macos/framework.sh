#!/bin/bash
set -euo pipefail
dir="$RUNNER_TEMP/sparkle"
mkdir -p "$dir"
curl -fsSL --retry 3 https://github.com/sparkle-project/Sparkle/releases/download/2.10.1/Sparkle-2.10.1.tar.xz -o "$dir/sdk.tar.xz"
echo "1a856d2a9edb8e628de88121d7be04cf0e2167f8641650b78fca00b14244cf27  $dir/sdk.tar.xz" | shasum -a 256 -c -
tar -xf "$dir/sdk.tar.xz" -C "$dir"
xcrun clang -arch arm64 -fobjc-arc -fblocks -dynamiclib -F "$dir" -framework Cocoa \
    -framework Sparkle -Wl,-rpath,@loader_path -install_name @rpath/RavenUpdates.dylib \
    tools/macos/Updater.m -o "$dir/RavenUpdates.dylib"
python -c 'import ctypes,sys; assert ctypes.CDLL(sys.argv[1]).rs_link(0)' "$dir/RavenUpdates.dylib"
xcrun clang -arch arm64 -fobjc-arc -fblocks -F "$dir" -framework Cocoa \
    -framework Sparkle -Wl,-rpath,@loader_path tools/macos/test_gate.m -o "$dir/test_gate"
"$dir/test_gate"
