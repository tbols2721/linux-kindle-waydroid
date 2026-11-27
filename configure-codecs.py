#!/usr/bin/python3 -I
"""Configure the codec workaround for the tested ARM64-only vendor image."""
import argparse
import configparser
import hashlib
import io
import os
import re
import stat
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

VENDOR_SHA256 = "629befa189a36fc82d35723efcc00b01e01cfee08e9f3d09872c063855863ad1"
MANIFEST = Path("etc/vintf/manifest.xml")
OMX = "android.hardware.media.omx"


def without_omx(raw):
    root = ET.fromstring(raw)
    if root.tag != "manifest":
        raise ValueError("Expected an Android VINTF manifest")
    count = sum(hal.findtext("name") == OMX for hal in root.findall("hal"))
    if count == 0:
        return raw
    if count != 1:
        raise ValueError("Unexpected number of OMX declarations")

    def keep_other_hal(match):
        hal = ET.fromstring(match[0].strip())
        return b"" if hal.findtext("name") == OMX else match[0]

    changed = re.sub(rb"(?ms)^[ \t]*<hal\b[^>]*>.*?</hal>[ \t]*\n?", keep_other_hal, raw)
    expected = [hal for hal in root.findall("hal") if hal.findtext("name") != OMX]
    actual = ET.fromstring(changed).findall("hal")
    if [ET.tostring(hal) for hal in actual] != [ET.tostring(hal) for hal in expected]:
        raise ValueError("Unexpected change to the vendor manifest")
    return changed


def replace(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def configure(directory, apply):
    cfg_path = directory / "waydroid.cfg"
    cfg = configparser.ConfigParser()
    with cfg_path.open() as stream:
        cfg.read_file(stream)
    options = cfg["waydroid"]
    if options["arch"] != "arm64_only" or options["vendor_type"] != "MAINLINE":
        raise ValueError("This workaround applies to the tested ARM64-only MAINLINE build")
    if not options.getboolean("mount_overlays", fallback=True):
        raise ValueError("Enable Waydroid vendor overlays first")
    image = Path(options["images_path"]) / "vendor.img"
    with image.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != VENDOR_SHA256:
            raise ValueError("Vendor image differs from the tested build; skipping codec edits")
    base = subprocess.check_output(["debugfs", "-R", f"cat /{MANIFEST}", str(image)],
                                   stderr=subprocess.DEVNULL)
    overlay = directory / "overlay/vendor" / MANIFEST
    current = overlay.read_bytes() if overlay.exists() else base
    patched = without_omx(current)
    manifest_change = current != patched
    prop_change = cfg.get("properties", "debug.stagefright.ccodec", fallback="") != "1"
    if not manifest_change and not prop_change:
        print("Codec settings match the reference setup.")
        return
    if not apply:
        print("Codec changes are available. Use --apply with the reader closed.")
        return
    if manifest_change:
        replace(overlay, patched)
    if prop_change:
        if not cfg.has_section("properties"):
            cfg.add_section("properties")
        cfg["properties"]["debug.stagefright.ccodec"] = "1"
        output = io.StringIO()
        cfg.write(output)
        replace(cfg_path, output.getvalue().encode())
    print("Codec configuration updated.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="apply changes and refresh Waydroid")
    args = parser.parse_args()
    if args.apply:
        if os.geteuid():
            parser.error("--apply requires root")
        state = subprocess.check_output(["waydroid", "status"], text=True)
        if not re.search(r"(?m)^Session:\s+STOPPED\s*$", state):
            parser.error("Close the active Waydroid session before applying the change")
    try:
        configure(Path("/var/lib/waydroid"), args.apply)
        if args.apply:
            subprocess.run(["waydroid", "upgrade", "--offline"], check=True)
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
