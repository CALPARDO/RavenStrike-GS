"""Exercise a signed offline upgrade using the packaged installer and GUI."""

import atexit
import base64
import io
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from nacl.signing import SigningKey

from desktop_install import APP, EXE, HELPER, child_env
from desktop_release import FEED, PACKAGES, config, manifest
from desktop_updates import STAMP, check


def main():
    package = Path("dist") / APP
    target = (
        "windows-x64"
        if sys.platform == "win32"
        else ("linux-arm64" if platform.machine() == "aarch64" else "linux-x64")
    )
    key = SigningKey.generate()
    public = base64.b64encode(bytes(key.verify_key)).decode()
    current = config("v1.0.0", target, public)
    tag = "dev-42-123456abcdef"
    with tempfile.TemporaryDirectory(prefix="GS update smoke ") as tmp:
        root = Path(tmp).resolve()
        live = root / "old GS"
        shutil.copytree(package, live, symlinks=True)
        (live / "_internal" / STAMP).write_text(json.dumps(current))
        (live / "old-marker").touch()
        shutil.copytree(package, root / APP, symlinks=True)
        (root / APP / "_internal" / STAMP).write_text(
            json.dumps(dict(current, tag=tag))
        )
        for name in PACKAGES.values():
            (root / name).touch()
        name = PACKAGES[target]
        shutil.make_archive(
            str(root / name.split(".")[0]),
            "zip" if name.endswith(".zip") else "gztar",
            root,
            APP,
        )
        signed = key.sign(manifest(tag, root))
        envelope = json.dumps({"signed": base64.b64encode(signed).decode()}).encode()

        def fetch(url):
            if url.endswith(FEED):
                return io.BytesIO(envelope)
            assert url.endswith(f"/download/{tag}/{name}")
            return (root / name).open("rb")

        ready, stage, cleanup = check(current, live, fetch, target=tag)
        assert ready == tag
        atexit.unregister(cleanup)
        env = child_env()
        env["QT_QPA_PLATFORM"] = "windows" if sys.platform == "win32" else "offscreen"
        result = subprocess.run(
            [str(stage / HELPER), str(live), "--verify-only"],
            cwd=stage,
            check=False,
            env=env,
            input=b"install\n",
            timeout=130,
        )
        if result.returncode and (stage / "install-error.txt").exists():
            raise RuntimeError(
                (stage / "install-error.txt").read_text(encoding="utf-8")
            )
        result.check_returncode()
        assert (live / EXE).is_file() and not (live / "old-marker").exists()
        assert (stage / "previous" / "old-marker").exists()
        assert json.loads((live / "_internal" / STAMP).read_bytes())["tag"] == tag


if __name__ == "__main__":
    main()
