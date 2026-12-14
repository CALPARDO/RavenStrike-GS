"""Exercise the packaged GS against local, disposable, signed updates on a Mac runner."""
import base64
import os
import plistlib
import secrets
import subprocess as sp
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import release

sdk = Path(os.environ["RUNNER_TEMP"]) / "sparkle"
app_name = "RavenStrike-GS.app"
seed = base64.b64encode(secrets.token_bytes(32))
public = sp.check_output(["swift", "-e", """
import Foundation
import CryptoKit
let key = try Curve25519.Signing.PrivateKey(rawRepresentation: Data(base64Encoded: readLine()!)!)
print(key.publicKey.rawRepresentation.base64EncodedString())
"""], input=seed+b"\n").decode().strip()


def run(*cmd):
    sp.run(cmd, check=True)


def sign(*args):
    return sp.check_output([sdk/"bin/sign_update", "--ed-key-file", "-", *args],
                           input=seed+b"\n").decode().strip()


def make_app(path, tag, mode, work, url, identifier):
    run("ditto", "dist/"+app_name, path)
    lib = path/"Contents/Frameworks"
    run("ditto", sdk/"Sparkle.framework", lib/"Sparkle.framework")
    run("ditto", sdk/"probe.dylib", lib/"RavenUpdates.dylib")
    plist = path/"Contents/Info.plist"
    release.configure(plist, tag, public)
    info = plistlib.loads(plist.read_bytes())
    info.update(CFBundleIdentifier=identifier, SUFeedURL=url+"/appcast.xml",
                ProbeMode=mode, ProbeDirectory=str(work),
                # Permit the isolated probe to stage a download without a GUI click.
                SUAllowsAutomaticUpdates=True,
                NSAppTransportSecurity={"NSAllowsLocalNetworking": True})
    plist.write_bytes(plistlib.dumps(info))
    run("codesign", "--force", "--sign", "-", path)
    run("codesign", "--verify", "--strict", "--deep", path)


def wait_for(work, name, seconds=80):
    for _ in range(seconds*2):
        if (work/name).exists():
            return (work/name).read_text()
        if (work/"missing").exists():
            raise RuntimeError("Sparkle did not start in packaged GS")
        time.sleep(.5)
    raise TimeoutError(f"Missing {name}, observed {list(work.iterdir())}")


def trial(mode, work):
    paths = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            feed = self.path.split("?")[0] == "/appcast.xml"
            paths.append("feed" if feed else "zip")
            path = work / ("appcast.xml" if feed else release.ARCHIVE)
            self.send_response(200)
            self.send_header("Content-Type", "application/xml" if feed else "application/zip")
            self.send_header("Content-Length", str(path.stat().st_size))
            self.end_headers()
            with path.open("rb") as fp:
                while buf := fp.read(1024*1024):
                    self.wfile.write(buf)
            if not feed or mode == "bad-feed":
                (work/"response").touch()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        identifier = "com.calpardo.ravenstrike.test"+secrets.token_hex(6)
        target = work/"installed"/app_name
        new = work/"update"/app_name
        make_app(target, "v1.0.0", mode, work, url, identifier)
        make_app(new, "v1.0.1", mode, work, url, identifier)
        zipfile = work/release.ARCHIVE
        # Build the production ZIP and GitHub feed. Only the local URL is rewritten.
        sp.run(["bash", Path(__file__).resolve().with_name("archive.sh"), new],
               cwd=work, check=True, env=dict(os.environ, RELEASE_TAG="v1.0.1",
               SPARKLE_PRIVATE_KEY=seed.decode(), SPARKLE_PUBLIC_KEY=public))
        feed = work/"appcast.xml"
        sign("--verify", feed)
        data = feed.read_bytes()
        assert release.RELEASES.encode() in data
        # Extract the unsigned document using its original serializer.
        from xml.etree import ElementTree as ET
        item = ET.fromstring(data).find("channel/item/enclosure")
        sig = item.get(f"{{{release.NS}}}edSignature")
        sign("--verify", zipfile, sig)
        assert int(item.get("length")) == zipfile.stat().st_size
        data = release.appcast("v1.0.1", zipfile.stat().st_size, sig)
        feed.write_bytes(data.replace(release.RELEASES.encode(), url.encode()))
        sign(feed)
        sign("--verify", feed)
        if mode == "bad-feed":
            feed.write_bytes(feed.read_bytes().replace(b"Read the release", b"Fake the release"))
        elif mode == "bad-zip":
            with zipfile.open("r+b") as fp:
                fp.seek(4000)
                byte = fp.read(1)[0]
                fp.seek(4000)
                fp.write(bytes([byte^1]))
        Thread(target=server.serve_forever, daemon=True).start()
        exe = target/"Contents/MacOS/RavenStrike-GS"
        proc = sp.Popen([exe])
        try:
            assert wait_for(work, "started") == "1.0.0"
            if mode.startswith("bad"):
                assert wait_for(work, "rejected") == "1.0.0"
                assert not (work/"staged").exists()
                assert ("zip" in paths) == (mode == "bad-zip")
                proc.wait(20)
                assert plistlib.loads((target/"Contents/Info.plist").read_bytes())["CFBundleVersion"] == "1.0.0"
            else:
                assert wait_for(work, "staged") == "1.0.0"
                proc.wait(30)
                if mode == "quit":
                    for _ in range(80):
                        if (target/"Contents/Info.plist").exists() and plistlib.loads(
                                (target/"Contents/Info.plist").read_bytes())["CFBundleVersion"] == "1.0.1":
                            break
                        time.sleep(.5)
                    assert not (work/"launched").exists()
                    sp.run([exe], check=True, timeout=20)
                assert wait_for(work, "launched") == "1.0.1"
                assert "zip" in paths and "feed" in paths
                run("codesign", "--verify", "--strict", "--deep", target)
            print("PASS", mode, paths, flush=True)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            server.shutdown()


run("xcrun", "clang", "-arch", "arm64", "-fobjc-arc", "-fblocks", "-dynamiclib",
    "-F", sdk, "-framework", "Cocoa", "-framework", "Sparkle", "-Wl,-rpath,@loader_path",
    "-install_name", "@rpath/RavenUpdates.dylib", "tools/macos/test_host.m", "-o", sdk/"probe.dylib")
for mode in ("restart", "quit", "bad-feed", "bad-zip"):
    with tempfile.TemporaryDirectory(dir=Path.home()) as work:
        print("Testing", mode, flush=True)
        trial(mode, Path(work))
