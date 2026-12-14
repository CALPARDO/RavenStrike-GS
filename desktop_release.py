"""Release metadata shared by Windows and Linux packages and the signing job."""

import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path

PACKAGES = {
    "windows-x64": "RavenStrike-GS-windows-x64.zip",
    "linux-x64": "RavenStrike-GS-linux-x64.tar.gz",
    "linux-arm64": "RavenStrike-GS-linux-arm64.tar.gz",
}
FEED = "desktop-updates.json"


DEV_TAG = re.compile(r"dev-([1-9][0-9]{0,9})-([0-9a-f]{12})")


def version(tag):
    if match := DEV_TAG.fullmatch(tag):
        return (int(match[1]),)
    if not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag):
        raise ValueError("Expected a stable vMAJOR.MINOR.PATCH tag")
    return tuple(map(int, tag[1:].split(".")))


def config(tag, platform, public):
    version(tag)
    if platform not in PACKAGES or len(base64.b64decode(public, validate=True)) != 32:
        raise ValueError("Invalid desktop update configuration")
    return {"tag": tag, "platform": platform, "public": public}


def manifest(tag, directory):
    version(tag)
    packages = {}
    for name in PACKAGES.values():
        path = directory / name
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        packages[name] = {"size": path.stat().st_size, "sha256": digest}
    return json.dumps({"tag": tag, "packages": packages}, sort_keys=True).encode()


if __name__ == "__main__":
    tag = os.environ["RELEASE_TAG"]
    if sys.argv[1] == "configure":
        data = config(tag, sys.argv[2], os.environ["SPARKLE_PUBLIC_KEY"])
        Path("desktop-release.json").write_text(json.dumps(data), encoding="utf-8")
    elif sys.argv[1] == "manifest":
        Path(FEED).write_bytes(manifest(tag, Path(sys.argv[2])))
    else:
        raise SystemExit("Unknown release command")
