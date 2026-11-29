#!/usr/bin/python3
"""Check native resolution and pointer alignment in the open X11 reader."""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import gi

gi.require_version("Wnck", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Wnck


def run(*args, env=None):
    return subprocess.check_output(list(map(str, args)), env=env, text=True, timeout=3).strip()


def coordinates(command, keys, *, window=None, env=None):
    args = ["xdotool", command, "--shell"]
    if window is not None:
        args.append(window)
    fields = dict(line.split("=", 1) for line in run(*args, env=env).splitlines())
    return tuple(int(fields[key]) for key in keys)


def size(window, env=None):
    return coordinates("getwindowgeometry", ("WIDTH", "HEIGHT"), window=window, env=env)


def pointer(env=None):
    return coordinates("getmouselocation", ("X", "Y"), env=env)


def android_size():
    viewport = run(sys.executable, Path(__file__).with_name("reader_android.py"), "viewport")
    match = re.search(r"orientation=(\d+), logicalFrame=Rect\(([^)]+)\), physicalFrame=Rect\(([^)]+)\), "
                      r"deviceWidth=(\d+), deviceHeight=(\d+)", viewport)
    if not match:
        raise RuntimeError(f"Unexpected Android viewport: {viewport}")
    rotation, logical, physical, width, height = match.groups()
    if logical == physical == f"0, 0 - {width}, {height}":
        axes = int(width), int(height)
        return axes[::-1] if int(rotation) % 2 else axes
    return f"logical {logical}, physical {physical}, device {width}x{height}"


def check_pointer(window, shape, private):
    width, height = shape
    for x, y in [(width // 5, height // 4), (width * 4 // 5, height * 3 // 4)]:
        deadline = time.monotonic() + 2
        while True:
            # GTK may still be handling its resize. Send a fresh motion at the test point.
            run("xdotool", "mousemove", "--window", window, x + 4, y)
            time.sleep(0.05)
            run("xdotool", "mousemove", "--window", window, x, y)
            time.sleep(0.05)
            actual = pointer(private)
            if max(abs(x - actual[0]), abs(y - actual[1])) <= 1:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Pointer at {(x, y)} reached {actual} on the private display")


def check_size(label, window, weston, private, *, expected=None):
    deadline = time.monotonic() + 8
    while True:
        host = size(window)
        vnc = tuple(map(int, run("xdotool", "getdisplaygeometry", env=private).split()))
        output = size(weston, private)
        try:
            android = android_size()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            android = str(exc)
        if host == vnc == output == android and (expected is None or host == expected):
            check_pointer(window, host, private)
            print(f"{label}: {host[0]}x{host[1]}, all four sizes and both pointer positions match.")
            return host
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{label}: expected {expected}, window {host}, TigerVNC {vnc}, "
                               f"Weston {output}, Android {android}")
        time.sleep(0.1)


def set_maximized(window, horizontal, vertical):
    if horizontal and vertical:
        window.maximize()
    elif horizontal:
        window.maximize_horizontally()
    elif vertical:
        window.maximize_vertically()
    else:
        window.unmaximize()
    Gdk.Display.get_default().flush()
    deadline = time.monotonic() + 3
    context = GLib.MainContext.default()
    while True:
        while context.pending():
            context.iteration(False)
        window.get_screen().force_update()
        if window.is_maximized_horizontally() == horizontal and window.is_maximized_vertically() == vertical:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("The window manager did not apply the maximize or restore request")
        time.sleep(0.05)


def main():
    match = re.search(r"^Wayland display:\s+kindle-(session\.[A-Za-z0-9]+)$", run("waydroid", "status"), re.M)
    if not match:
        raise RuntimeError("Open the Kindle reader before running this check")
    session = Path(os.environ["XDG_RUNTIME_DIR"]) / "kindle-reader" / match[1]
    private = dict(os.environ, DISPLAY=":" + (session / "display").read_text().strip(),
                   XAUTHORITY=str(session / "Xauthority"))
    weston = run("xdotool", "search", "--limit", 1, "--class", "^Weston Compositor$", env=private)
    screen = Wnck.Screen.get_default()
    screen.force_update()
    socket_arg = os.fsencode(session / "vnc.sock")
    for reader in screen.get_windows():
        if reader.get_name() != "Kindle for Android":
            continue
        cmdline = Path(f"/proc/{reader.get_pid()}/cmdline")
        if cmdline.is_file() and socket_arg in cmdline.read_bytes().split(b"\0"):
            break
    else:
        raise RuntimeError("Could not find the desktop window for this Waydroid session")
    window = reader.get_xid()
    active = screen.get_active_window()
    cursor = pointer()
    horizontal, vertical = reader.is_maximized_horizontally(), reader.is_maximized_vertically()
    minimized = reader.is_minimized()
    original = None
    try:
        run("xdotool", "windowactivate", "--sync", window)
        set_maximized(reader, False, False)
        x, y, _, _ = reader.get_geometry()
        original = size(window)
        set_maximized(reader, True, True)
        max_w, max_h = check_size("Maximized", window, weston, private)
        test_x, test_y, _, _ = reader.get_geometry()
        set_maximized(reader, False, False)
        # Keep the pointer test points on the monitor while changing aspect ratio.
        run("xdotool", "windowmove", window, test_x, test_y)
        check_size("Restored", window, weston, private, expected=original)
        side = min(max_w, max_h)
        for label, target in [("Portrait", (side * 2 // 3, side * 9 // 10)),
                              ("Landscape", (side * 9 // 10, side * 2 // 3))]:
            target = tuple(max(240, n) for n in target)
            run("xdotool", "windowsize", window, *target)
            check_size(label, window, weston, private, expected=target)
        run("xdotool", "windowsize", window, *original)
        check_size("Back to the original size", window, weston, private, expected=original)
    finally:
        try:
            if original is not None:
                set_maximized(reader, False, False)
                run("xdotool", "windowmove", window, x, y, "windowsize", window, *original)
            set_maximized(reader, horizontal, vertical)
            if minimized:
                reader.minimize()
            Gdk.Display.get_default().flush()
        finally:
            try:
                if active and active.get_xid() != window:
                    run("xdotool", "windowactivate", active.get_xid())
            finally:
                run("xdotool", "mousemove", *cursor)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
