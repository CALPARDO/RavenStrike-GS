"""Build the macOS bundle metadata and a single-build Sparkle feed."""
import base64
import os
import plistlib
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

RELEASES = "https://github.com/CALPARDO/RavenStrike-GS/releases"
NS = "http://www.andymatuschak.org/xml-namespaces/sparkle"
ARCHIVE = "RavenStrike-GS-macos-arm64.zip"


def version(tag):
    if not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag):
        raise ValueError("Expected a stable vMAJOR.MINOR.PATCH tag")
    return tag[1:]


def metadata(tag, number):
    dev = re.fullmatch(r"dev-([1-9][0-9]{0,9})-[0-9a-f]{12}", tag)
    if dev:
        if str(number) != dev[1]:
            raise ValueError("Development build number mismatch")
        display = f"Development {tag[4:]}"
    else:
        display = version(tag)
    if number is None:
        return display, display
    if not re.fullmatch(r"[1-9][0-9]{0,9}", str(number)):
        raise ValueError("Invalid build number")
    return f"100.{number}.0", display


def configure(path, tag, public, number=None):
    build, display = metadata(tag, number)
    if len(base64.b64decode(public, validate=True)) != 32:
        raise ValueError("Invalid Sparkle public key")
    info = plistlib.loads(path.read_bytes())
    info.update(
        CFBundleIdentifier="com.calpardo.ravenstrike.gs",
        CFBundleVersion=build,
        RavenTag=tag,
        RavenBuildNumber=int(number or 0),
        CFBundleShortVersionString=build if tag.startswith("dev-") else display,
        SUFeedURL=f"{RELEASES}/latest/download/appcast.xml",
        SUPublicEDKey=public,
        SUEnableAutomaticChecks=False,
        SUAutomaticallyUpdate=False,
        SUVerifyUpdateBeforeExtraction=True,
        SURequireSignedFeed=True,
        SUSignedFeedFailureExpirationInterval=0,
    )
    path.write_bytes(plistlib.dumps(info))


def appcast(tag, length, signature, number=None):
    build, display = metadata(tag, number)
    if length <= 0 or len(base64.b64decode(signature, validate=True)) != 64:
        raise ValueError("Invalid update archive or signature")
    ET.register_namespace("sparkle", NS)
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "RavenStrike GS"
    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = f"RavenStrike GS {tag}"
    ET.SubElement(item, f"{{{NS}}}version").text = build
    ET.SubElement(item, f"{{{NS}}}shortVersionString").text = display
    if tag.startswith("dev-"):
        ET.SubElement(item, f"{{{NS}}}channel").text = "development"
    ET.SubElement(item, "description").text = (
        f'<a href="{RELEASES}/tag/{tag}">Read the release notes</a>'
    )
    enclosure = ET.SubElement(item, "enclosure", url=f"{RELEASES}/download/{tag}/{ARCHIVE}",
                              length=str(length), type="application/octet-stream")
    enclosure.set(f"{{{NS}}}edSignature", signature)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    tag = os.environ["RELEASE_TAG"]
    number = os.getenv("GS_BUILD_NUMBER")
    if sys.argv[1] == "configure":
        configure(Path(sys.argv[2]), tag, os.environ["SPARKLE_PUBLIC_KEY"], number)
    elif sys.argv[1] == "feed":
        Path("appcast.xml").write_bytes(appcast(tag, Path(ARCHIVE).stat().st_size, sys.argv[2], number))
    else:
        raise SystemExit("Expected configure or feed")
