#!/usr/bin/python3
import configparser
import logging
import os
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path

import gbinder
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkVnc", "2.0")
from gi.repository import Gdk, GLib, Gtk, GtkVnc
from reader_clipboard import ReaderClipboard


WINDOW_STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "kindle-android/window-size"


def launch_geometry():
    display = Gdk.Display.get_default()
    monitor = display.get_primary_monitor() or display.get_monitor(0)
    area = monitor.get_workarea()
    try:
        width, height = map(int, WINDOW_STATE.read_text().split())
        if min(width, height) < 240:
            raise ValueError("Invalid saved window size")
    except (OSError, ValueError):
        width, height = 1080, 900
    width, height = min(width, area.width), min(height, area.height)
    factor = monitor.get_scale_factor()
    # Android fills one axis of its fixed physical display. Matching the
    # client height avoids resampling even if the user changes the width.
    return width, height, monitor.get_geometry().width * factor, height * factor


class AndroidWindowManager:
    # Android 13 IWindowManager.aidl. Check the SDK before using its method numbers.
    GET_BASE_DISPLAY_SIZE = 7
    SET_FORCED_DISPLAY_SIZE = 8
    SET_FORCED_DISPLAY_SCALING_MODE = 14

    def __init__(self):
        config = configparser.ConfigParser()
        config.read("/var/lib/waydroid/waydroid.cfg")
        settings = config["waydroid"]
        self.manager = gbinder.ServiceManager(
            "/dev/" + settings["binder"], settings["service_manager_protocol"],
            settings["binder_protocol"],
        )
        if not self.manager.is_present():
            raise RuntimeError("Waiting for Android")
        remote, status = self.manager.get_service_sync("window")
        if status or not remote:
            raise RuntimeError("Waiting for Android WindowManager")
        sdk = subprocess.run(
            ["waydroid", "prop", "get", "ro.build.version.sdk"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout.strip()
        if sdk != "33":
            raise RuntimeError(f"Expected Android 13, got SDK {sdk!r}")
        self.client = gbinder.Client(remote, "android.view.IWindowManager")
        remote, status = self.manager.get_service_sync("display")
        if status or not remote:
            raise RuntimeError("Waiting for Android DisplayManager")
        # Android's standard Binder DUMP_TRANSACTION has no interface header.
        self.display_service = gbinder.Client(remote, [])

    def call(self, method, *args):
        request = self.client.new_request()
        request.append_int32(0)  # Default Android display
        for value in args:
            request.append_int32(value)
        reply, status = self.client.transact_sync_reply(method, request)
        if status or reply is None:
            raise RuntimeError(f"WindowManager returned status {status}")
        reader = reply.init_reader()
        ok, exception = reader.read_int32()
        if not ok or exception:
            raise RuntimeError(f"WindowManager returned exception {exception}")
        return [reader.read_int32()[1] for _ in range(reader.bytes_remaining() // 4)]

    def size(self):
        present, width, height = self.call(self.GET_BASE_DISPLAY_SIZE)
        if not present or min(width, height) <= 0:
            raise RuntimeError("Android has no active display")
        return width, height

    def resize(self, target):
        if self.size() != target:
            self.call(self.SET_FORCED_DISPLAY_SIZE, *target)

    def keep_android_awake(self):
        remote, status = self.manager.get_service_sync("waydroidplatform")
        if status or not remote:
            raise RuntimeError("Waiting for the Waydroid platform service")
        client = gbinder.Client(remote, "lineageos.waydroid.IPlatform")
        request = client.new_request()
        request.append_int32(2)  # Settings.Global
        request.append_string16("stay_on_while_plugged_in")
        request.append_int32(1 | 2 | 4)  # AC, USB, wireless
        reply, status = client.transact_sync_reply(11, request)  # settingsPutInt
        if status or reply is None or reply.init_reader().read_int32() != (True, 0):
            raise RuntimeError("Could not enable Android's stay-awake setting")

    def physical_bounds(self, frame):
        # Read the same display projection Android uses to map pointer input.
        # The requested WindowManager scaling mode can differ from this result.
        with os.fdopen(os.memfd_create("kindle-display", os.MFD_CLOEXEC), "w+b") as output:
            request = self.display_service.new_request()
            writer = request.init_writer()
            writer.append_fd(output.fileno())
            writer.append_int32(0)  # No dump arguments
            _, status = self.display_service.transact_sync_reply(0x5F444D50, request)
            if status:
                raise RuntimeError(f"Could not read the Android display ({status})")
            output.seek(0)
            for line in output:
                if line.lstrip().startswith(b"mViewports="):
                    break
            else:
                raise RuntimeError("Waiting for Android display viewports")
        for viewport in re.findall(rb"DisplayViewport\{([^}]+)\}", line):
            if b"valid=true, isActive=true, displayId=0," not in viewport:
                continue
            match = re.search(
                rb"orientation=(\d),.*?physicalFrame=Rect\((\d+), (\d+) - (\d+), (\d+)\), "
                rb"deviceWidth=(\d+), deviceHeight=(\d+)", viewport,
            )
            if match:
                rotation, left, top, right, bottom, width, height = map(int, match.groups())
                # The input viewport uses rotated coordinates. Weston uses the
                # physical output's native coordinates.
                for _ in range(rotation):
                    left, top, right, bottom = height - bottom, left, height - top, right
                    width, height = height, width
                if ((width, height) == frame and 0 <= left < right <= width
                        and 0 <= top < bottom <= height):
                    return left, top, right, bottom
        raise RuntimeError("Waiting for the default Android display projection")


class ReaderViewport(Gtk.Overlay):
    def __init__(self, display):
        super().__init__()
        self.display = display
        self.frame = None
        self.bounds = None
        self.applied_target = None
        self.timer = 0
        self.busy = False
        self.manager = None
        self.last_error = None
        self.saved_size = None
        self.add(Gtk.DrawingArea())
        self.add_overlay(display)
        self.connect("get-child-position", self.position_display)
        self.connect("size-allocate", self.schedule_resize)
        display.connect("vnc-desktop-resize", self.frame_ready)
        GLib.timeout_add_seconds(2, self.refresh_projection)

    def frame_ready(self, display, width, height):
        self.frame = width, height
        self.bounds = None
        self.applied_target = None
        self.schedule_resize()

    def target_size(self):
        factor = self.get_scale_factor()
        w = self.get_allocated_width() * factor
        h = self.get_allocated_height() * factor
        fw, fh = self.frame
        # Keep the whole page inside the fixed output. Android requires at
        # least 200 pixels per dimension.
        scale = min(max(1, 200 / min(w, h)), fw / w, fh / h)
        return max(200, round(w * scale)), max(200, round(h * scale))

    def schedule_resize(self, *_):
        if self.frame and not self.busy and self.target_size() != self.applied_target:
            if self.timer:
                GLib.source_remove(self.timer)
            self.timer = GLib.timeout_add(250, self.start_resize)

    def start_resize(self):
        self.timer = 0
        target = self.target_size()
        change_size = self.applied_target != target
        self.busy = True
        threading.Thread(
            target=self.resize_android, args=(target, self.frame, change_size), daemon=True,
        ).start()
        return False

    def refresh_projection(self):
        # Android can change the projection when an activity opens, even if
        # the host window has kept the same size.
        if self.frame and not self.busy and not self.timer:
            self.start_resize()
        self.remember_size()
        return True

    def remember_size(self, *_):
        size = self.get_allocated_width(), self.get_allocated_height()
        if self.get_mapped() and size != self.saved_size and min(size) >= 240:
            try:
                WINDOW_STATE.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
                pending = WINDOW_STATE.with_suffix(".tmp")
                pending.write_text(f"{size[0]} {size[1]}\n")
                pending.replace(WINDOW_STATE)
                self.saved_size = size
            except OSError as exc:
                logging.warning("Could not save the Kindle window size: %s", exc)
        return False

    def resize_android(self, target, frame, change_size):
        # Android can still be booting. Keep all Binder waits off the GTK thread.
        try:
            if self.manager is None:
                self.manager = AndroidWindowManager()
                self.manager.keep_android_awake()
                # Request native pixels. DisplayManager reports the actual result.
                self.manager.call(self.manager.SET_FORCED_DISPLAY_SCALING_MODE, 1)
            if change_size:
                self.manager.resize(target)
            bounds = self.manager.physical_bounds(frame)
            GLib.idle_add(self.resize_done, target, bounds, None)
        except Exception as exc:
            self.manager = None
            GLib.idle_add(self.resize_done, target, None, str(exc))

    def resize_done(self, target, bounds, error):
        self.busy = False
        if error:
            if error != self.last_error:
                logging.warning("%s", error)
            self.last_error = error
            self.timer = GLib.timeout_add(1500, self.start_resize)
        else:
            self.last_error = None
            resized = target != self.applied_target
            self.applied_target = target
            if self.bounds != bounds:
                self.bounds = bounds
                self.queue_resize()
            if self.target_size() != target:
                self.schedule_resize()
            elif resized:
                # The display traversal may finish after WindowManager returns.
                self.timer = GLib.timeout_add(150, self.start_resize)
        return False

    def position_display(self, overlay, child, rect):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        rect.x, rect.y, rect.width, rect.height = 0, 0, w, h
        if not self.frame or not self.bounds:
            return True

        fw, fh = self.frame
        left, top, right, bottom = self.bounds
        page_w, page_h = right - left, bottom - top
        scale = min(w / page_w, h / page_h)
        rect.width, rect.height = round(fw * scale), round(fh * scale)
        rect.x = round((w - page_w * scale) / 2 - left * scale)
        rect.y = round((h - page_h * scale) / 2 - top * scale)
        return True


def main():
    window = Gtk.Window(title="Kindle for Android")
    width, height, _, _ = launch_geometry()
    window.set_default_size(width, height)
    window.set_size_request(240, 240)
    window.set_icon_name("waydroid")
    display = GtkVnc.Display()
    display.set_force_size(False)
    display.set_allow_resize(False)
    display.set_scaling(True)
    display.set_keep_aspect_ratio(True)
    ReaderClipboard(window, display)
    viewport = ReaderViewport(display)
    window.add(viewport)
    window.connect("delete-event", viewport.remember_size)
    window.connect("destroy", lambda *_: Gtk.main_quit())
    display.connect("vnc-disconnected", lambda *_: window.destroy())
    with socket.socket(socket.AF_UNIX) as connection:
        connection.connect(sys.argv[1])
        if not display.open_fd(connection.detach()):
            raise RuntimeError("Could not open the local Kindle display")
    window.show_all()
    display.grab_focus()
    Gtk.main()


if __name__ == "__main__":
    if sys.argv[1:] == ["--output-geometry"]:
        _, _, width, height = launch_geometry()
        print(f"{width}x{height}")
    elif sys.argv[1:] == ["--restore-scaling"]:
        manager = AndroidWindowManager()
        manager.call(manager.SET_FORCED_DISPLAY_SCALING_MODE, 0)
    else:
        main()
