"""Standalone installer, copied outside the live PyInstaller folder before exit."""

import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

APP = "RavenStrike-GS"
EXE = APP + (".exe" if sys.platform == "win32" else "")
HELPER = "install-update" + (".exe" if sys.platform == "win32" else "")


def child_env():
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    if sys.platform.startswith("linux"):
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def move(source, target):
    # Windows may still be releasing DLL handles after the parent exits.
    for attempt in range(100):
        if target.exists():
            raise FileExistsError(target)
        try:
            source.rename(target)
            return
        except PermissionError:
            if attempt == 99:
                raise
            time.sleep(0.2)


def replace(folder, live, launch=subprocess.Popen):
    staged = folder / APP
    previous = folder / "previous"
    if live.parent != folder.parent or live.is_symlink() or live == folder:
        raise ValueError("Invalid installation directory")
    for root in (live, staged):
        if not (root / EXE).is_file() or not (root / "_internal" / HELPER).is_file():
            raise ValueError(f"Incomplete application in {root}")
    command = [str(live / EXE)]
    options = {"cwd": live.parent, "env": child_env()}
    move(live, previous)
    try:
        move(staged, live)
        try:
            subprocess.run(command + ["--self-test"], **options, check=True, timeout=90)
            launch(command, **options)
        except (OSError, ValueError, subprocess.SubprocessError):
            move(live, staged)
            raise
    except (OSError, ValueError, subprocess.SubprocessError):
        move(previous, live)
        launch(command, **options)
        raise


if __name__ == "__main__":
    # The app holds this pipe until shutdown. An aborted restart sends no token.
    if sys.stdin.buffer.read() == b"install\n":
        folder = Path(sys.executable).parent
        try:
            replace(
                folder,
                Path(sys.argv[1]),
                launch=(lambda *args, **kwargs: None)
                if sys.argv[2:] == ["--verify-only"]
                else subprocess.Popen,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            (folder / "install-error.txt").write_text(
                traceback.format_exc(), encoding="utf-8"
            )
            sys.exit(1)
