#!/usr/bin/python3 -I
"""Check a standalone Kindle APK, then install it into the running Waydroid session.

The APK must carry a valid signature from Amazon's Kindle certificate, be the
Google Play edition (the Fire tablet edition redeclares Android system
permissions and cannot install), and contain native code for an ABI that
Android reports. It needs apksigner and aapt2 or aapt, from Debian's apksigner
and aapt packages or from Android SDK build-tools.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

PACKAGE = "com.amazon.kindle"
# Signer of Amazon's Kindle builds: CN=Amazon Services LLC.
AMAZON_CERT_SHA256 = "2f19adeb284eb36f7f07786152b9a1d14b21653203ad0b04ebbf9c73ab6d7625"


def find_tool(*names):
    for name in names:
        if found := shutil.which(name):
            return found
    roots = [os.environ.get(v) for v in ("ANDROID_HOME", "ANDROID_SDK_ROOT")]
    roots.append(str(Path.home() / "Android/Sdk"))
    for root in filter(None, roots):
        versions = sorted(Path(root, "build-tools").glob("*"), reverse=True,
                          key=lambda p: [int(x) for x in re.findall(r"\d+", p.name)])
        for version in versions:
            for name in names:
                if (candidate := version / name).is_file():
                    return str(candidate)
    return None


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=120)


def check(apk, apksigner, aapt):
    signed = run(apksigner, "verify", "--print-certs", str(apk))
    if signed.returncode:
        raise ValueError("The APK signature does not verify")
    digests = re.findall(r"(?m)^Signer #\d+ certificate SHA-256 digest: ([0-9a-f]{64})$",
                         signed.stdout)
    if digests != [AMAZON_CERT_SHA256]:
        raise ValueError("The APK is not signed by Amazon's Kindle certificate")

    badge_result = run(aapt, "dump", "badging", str(apk))
    if badge_result.returncode:
        raise ValueError("Could not verify APK package metadata")
    badging = badge_result.stdout
    package = re.search(r"(?m)^package: name='([^']+)' versionCode='(\d+)' versionName='([^']*)'",
                        badging)
    if not package or package[1] != PACKAGE:
        raise ValueError(f"The APK is not {PACKAGE}")
    abis = re.findall(r"'([^']+)'", (re.search(r"(?m)^native-code:(.*)$", badging) or [""])[0])

    permission_result = run(aapt, "dump", "permissions", str(apk))
    if permission_result.returncode:
        raise ValueError("Could not verify APK permissions")
    permissions = permission_result.stdout
    if re.search(r"(?m)^permission: (name=')?android\.permission\.", permissions):
        raise ValueError("This is the Fire tablet edition; use the Google Play edition")
    return package[3], package[2], abis


def android_abis():
    result = run("waydroid", "prop", "get", "ro.product.cpu.abilist")
    return [abi for abi in result.stdout.strip().split(",") if abi]


def installed():
    listing = run("waydroid", "app", "list").stdout
    return re.search(rf"(?m)^packageName: {re.escape(PACKAGE)}$", listing) is not None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path, help="standalone Kindle APK")
    parser.add_argument("--check", action="store_true", help="check the APK without installing")
    parser.add_argument("--reinstall", action="store_true",
                        help="replace an installed Kindle, keeping its data (closes the app)")
    args = parser.parse_args()

    apksigner = find_tool("apksigner")
    aapt = find_tool("aapt2", "aapt")
    if not apksigner or not aapt:
        parser.exit(1, "Install apksigner and aapt: sudo apt install apksigner aapt\n")
    try:
        name, code, abis = check(args.apk, apksigner, aapt)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Verified Kindle {name} (version code {code}, {', '.join(abis) or 'no native code'}).")
    if args.check:
        return

    if not re.search(r"(?m)^Session:\s+RUNNING\s*$", run("waydroid", "status").stdout):
        parser.exit(1, "Open Android first: ./launch-kindle-android.sh --setup\n")
    supported = android_abis()
    if abis and not set(abis) & set(supported):
        hint = " Run sudo ./install-arm-translation.sh." if "x86_64" in supported else ""
        parser.exit(1, f"Android supports {', '.join(supported)} but the APK needs "
                       f"{', '.join(abis)}.{hint}\n")
    if installed() and not args.reinstall:
        print("Kindle is already installed. Use --reinstall to replace it.")
        return
    run("waydroid", "app", "install", str(args.apk.resolve()))
    for _ in range(45):
        if installed():
            print("Kindle is installed. Close the setup window and open Kindle for Android.")
            return
        time.sleep(2)
    parser.exit(1, "Android did not register Kindle. To see the package manager's reason:\n"
                   f"  cp '{args.apk}' ~/.local/share/waydroid/data/waydroid_tmp/kindle.apk\n"
                   "  sudo waydroid shell -- pm install -r /data/waydroid_tmp/kindle.apk\n")


if __name__ == "__main__":
    sys.exit(main())
