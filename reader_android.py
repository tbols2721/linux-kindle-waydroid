"""Read the focused package or default display viewport from the local Waydroid session."""
import argparse
import configparser
import os
import re

import gbinder


def service_manager():
    config = configparser.ConfigParser()
    config.read("/var/lib/waydroid/waydroid.cfg")
    settings = config["waydroid"]
    return gbinder.ServiceManager(
        "/dev/" + settings["binder"], settings["service_manager_protocol"], settings["binder_protocol"],
    )


def service_dump(name, *args):
    manager = service_manager()
    remote, status = manager.get_service_sync(name)
    if status or not remote:
        raise RuntimeError(f"Android service {name} is unavailable")
    client = gbinder.Client(remote, [])
    with os.fdopen(os.memfd_create("reader-status"), "w+b") as out:
        request = client.new_request()
        writer = request.init_writer()
        writer.append_fd(out.fileno())
        writer.append_int32(len(args))
        for arg in args:
            writer.append_string16(arg)
        _, status = client.transact_sync_reply(0x5F444D50, request)  # Binder DUMP_TRANSACTION
        if status:
            raise RuntimeError(f"Could not read Android service {name}")
        out.seek(0)
        return out.read().decode(errors="replace")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("field", choices=("focus", "viewport"))
    args = parser.parse_args()
    try:
        if args.field == "focus":
            match = re.search(r"mCurrentFocus=Window\{[^\n}]*? u\d+ ([\w.]+)/",
                              service_dump("window", "displays"))
        else:
            viewports = next((line for line in service_dump("display").splitlines()
                              if line.lstrip().startswith("mViewports=")), "")
            match = re.search(r"(DisplayViewport\{[^}]*?valid=true, isActive=true, displayId=0,[^}]*\})",
                              viewports)
        if not match:
            parser.exit(1, f"Waiting for Android {args.field}\n")
        print(match[1])
    except (KeyError, OSError, RuntimeError, configparser.Error) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
