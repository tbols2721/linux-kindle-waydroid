#!/usr/bin/python3
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import gbinder
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkVnc", "2.0")
from gi.repository import Gdk, GLib, Gtk, GtkVnc
from reader_android import service_manager
from reader_clipboard import ReaderClipboard


WINDOW_STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "kindle-android/window-size"


def output_size(width, height, factor):
    # Weston 13's X11 backend accepts 128 through 8192 pixels on each axis.
    scale = min(factor, 8192 / width, 8192 / height)
    return max(128, round(width * scale)), max(128, round(height * scale))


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
    return width, height, *output_size(width, height, monitor.get_scale_factor())


class AndroidWindowManager:
    # Android 13 IWindowManager.aidl. Check the SDK before using its method numbers.
    CLEAR_FORCED_DISPLAY_SIZE = 9
    SET_FORCED_DISPLAY_SCALING_MODE = 14

    def __init__(self):
        self.manager = service_manager()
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


def prepare_android():
    # The desktop can resize while Android boots. Keep Binder waits off the GTK thread.
    last_error = None
    while True:
        try:
            manager = AndroidWindowManager()
            manager.keep_android_awake()
            # Earlier readers saved a forced logical size. Let Android follow Weston.
            manager.call(manager.CLEAR_FORCED_DISPLAY_SIZE)
            return
        except (RuntimeError, OSError, KeyError, subprocess.SubprocessError) as exc:
            if str(exc) != last_error:
                last_error = str(exc)
                logging.warning("%s", exc)
            time.sleep(1.5)


class ReaderDisplay(GtkVnc.Display):
    def __init__(self, session_dir):
        super().__init__()
        number = (session_dir / "display").read_text().strip()
        self.x_env = dict(os.environ, DISPLAY=f":{number}", XAUTHORITY=str(session_dir / "Xauthority"))
        self.frame = None
        self.output = None
        self.timer = 0
        self.saved_size = None
        self.set_force_size(False)
        # GTK-VNC's automatic requests use GTK units. Request device pixels on HiDPI too.
        self.set_allow_resize(False)
        self.set_scaling(True)
        self.set_keep_aspect_ratio(True)
        self.connect("vnc-desktop-resize", self.frame_ready)
        self.connect("size-allocate", self.schedule_resize)
        self.connect("notify::scale-factor", self.schedule_resize)

    def target_size(self):
        return output_size(
            self.get_allocated_width(), self.get_allocated_height(), self.get_scale_factor(),
        )

    def frame_ready(self, display, width, height):
        self.frame = width, height
        self.schedule_resize()

    def schedule_resize(self, *_):
        if self.frame and self.get_mapped():
            if self.timer:
                GLib.source_remove(self.timer)
            if self.frame == self.target_size():
                self.timer = GLib.idle_add(self.fit_display)
            else:
                self.timer = GLib.timeout_add(350, self.fit_display)

    def fit_display(self):
        self.timer = 0
        target = self.target_size()
        self.remember_size()
        if self.frame != target:
            # The desktop-resize event confirms the server accepted the request.
            self.get_connection().set_size(*target)
            self.timer = GLib.timeout_add(1500, self.fit_display)
        elif self.output != target:
            try:
                # Only the reader's Weston window lives on this private X display.
                subprocess.run(
                    ["xdotool", "search", "--limit", "1", "--class", "^Weston Compositor$",
                     "windowsize", *map(str, target)],
                    env=self.x_env, check=True, timeout=2,
                )
                self.output = target
            except (OSError, subprocess.SubprocessError) as exc:
                logging.warning("Could not resize the private Weston window: %s", exc)
                self.timer = GLib.timeout_add(1500, self.fit_display)
        return False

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


class StartupNotice(Gtk.Frame):
    def __init__(self, session_dir, setup):
        super().__init__()
        self.session_dir = session_dir
        app = "Android setup" if setup else "Kindle"
        self.messages = {
            "boot": "Starting Android…",
            "opening": f"Opening {app}…",
            "boot-failed": "Android did not finish starting.",
            "display-failed": "Android could not configure the reader display.",
            "open-failed": f"{app} did not open.",
        }
        self.stage = None
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.START)
        self.set_margin_top(12)
        self.get_style_context().add_class("app-notification")
        row = Gtk.Box(spacing=12, margin=8)
        self.label = Gtk.Label()
        self.label.set_line_wrap(True)
        row.pack_start(self.label, True, True, 0)
        self.retry = Gtk.Button.new_with_label("Retry")
        self.retry.connect("clicked", self.request_retry)
        row.pack_start(self.retry, False, False, 0)
        self.add(row)

    def request_retry(self, button):
        (self.session_dir / "retry").touch()
        button.set_sensitive(False)

    def refresh(self):
        try:
            stage = (self.session_dir / "starting").read_text().strip()
        except FileNotFoundError:
            self.hide()
            return False
        if stage != self.stage:
            self.stage = stage
            self.label.set_text(self.messages.get(stage, self.messages["boot"]))
            self.retry.set_visible(stage.endswith("-failed"))
        # The launcher can fail again between two GTK updates.
        if self.retry.get_visible():
            self.retry.set_sensitive(not (self.session_dir / "retry").exists())
        return True


def main():
    window = Gtk.Window(title="Kindle for Android")
    width, height, _, _ = launch_geometry()
    window.set_default_size(width, height)
    window.set_size_request(240, 240)
    window.set_icon_name("waydroid")
    vnc_socket = Path(sys.argv[1])
    display = ReaderDisplay(vnc_socket.parent)
    ReaderClipboard(window, display)
    overlay = Gtk.Overlay()
    overlay.add(display)
    notice = StartupNotice(vnc_socket.parent, "--setup" in sys.argv[2:])
    overlay.add_overlay(notice)
    window.add(overlay)
    window.connect("delete-event", display.remember_size)
    window.connect("destroy", lambda *_: Gtk.main_quit())
    display.connect("vnc-disconnected", lambda *_: window.destroy())
    with socket.socket(socket.AF_UNIX) as connection:
        connection.connect(str(vnc_socket))
        if not display.open_fd(connection.detach()):
            raise RuntimeError("Could not open the local Kindle display")
    window.show_all()
    if notice.refresh():
        GLib.timeout_add(200, notice.refresh)
    display.grab_focus()
    threading.Thread(target=prepare_android, daemon=True).start()
    Gtk.main()


if __name__ == "__main__":
    if sys.argv[1:] == ["--output-geometry"]:
        _, _, width, height = launch_geometry()
        print(f"{width}x{height}")
    elif sys.argv[1:] == ["--restore-scaling"]:
        # A launcher already running during an update uses this on exit.
        manager = AndroidWindowManager()
        manager.call(manager.SET_FORCED_DISPLAY_SCALING_MODE, 0)
    else:
        main()
