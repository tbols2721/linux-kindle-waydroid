"""Transfer plain text on a shortcut between GTK and Waydroid's clipboard."""
import configparser

import gbinder
from gi.repository import Gdk, GLib, Gtk


class ReaderClipboard:
    INTERFACE = "vendor.waydroid.clipboard@1.0::IWaydroidClipboard"

    def __init__(self, window, display):
        self.window = window
        self.desktop = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.manager = None
        self.client = None
        self.pending = 0
        display.connect("key-press-event", self.key_press)

    def call(self, code, text=None):
        if self.client is None:
            config = configparser.ConfigParser()
            config.read("/var/lib/waydroid/waydroid.cfg")
            device = config["waydroid"]["hwbinder"]
            self.manager = gbinder.ServiceManager("/dev/" + device, "hidl", "hidl")
            remote, status = self.manager.get_service_sync(self.INTERFACE + "/default")
            if status or not remote:
                raise RuntimeError("Waydroid clipboard unavailable")
            self.client = gbinder.Client(remote, self.INTERFACE)
        request = self.client.new_request()
        if text is not None:
            request.append_hidl_string(text)
        reply, status = self.client.transact_sync_reply(code, request)
        if status or reply is None:
            self.client = None
            raise RuntimeError("Waydroid clipboard transfer failed")
        reader = reply.init_reader()
        ok, exception = reader.read_int32()
        if not ok or exception:
            raise RuntimeError("Waydroid rejected the clipboard transfer")
        if code == 2:
            return reader.read_hidl_string() or ""

    def key_press(self, widget, event):
        mods = event.state & Gtk.accelerator_get_default_mod_mask()
        ctrl = Gdk.ModifierType.CONTROL_MASK
        shift = Gdk.ModifierType.SHIFT_MASK
        key = Gdk.keyval_to_lower(event.keyval)
        if mods not in (ctrl, ctrl | shift) or key not in (Gdk.KEY_c, Gdk.KEY_v):
            return False
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0
        try:
            if key == Gdk.KEY_v:
                text = self.desktop.wait_for_text()
                if not text:
                    return True
                # Binder has a per-process transaction buffer of about 1 MiB.
                if len(text.encode("utf-8")) > 900_000 or "\0" in text:
                    self.window.error_bell()
                    return True
                self.call(1, text)
                return bool(mods & shift)  # Shift stages text for the Android Paste menu.
            previous = self.call(2)
            if mods & shift:
                if previous:
                    self.desktop.set_text(previous, -1)
                return True
            # Let the app receive Ctrl+C first. Copy its resulting selection.
            attempts = 0

            def after_copy():
                nonlocal attempts
                attempts += 1
                try:
                    current = self.call(2) if self.window.is_active() else ""
                    if current and (current != previous or attempts == 8):
                        self.desktop.set_text(current, -1)
                    elif self.window.is_active() and attempts < 8:
                        return True
                except (RuntimeError, KeyError, OSError):
                    self.window.error_bell()
                self.pending = 0
                return False

            self.pending = GLib.timeout_add(80, after_copy)
        except (RuntimeError, KeyError, OSError):
            self.window.error_bell()
            return key == Gdk.KEY_v or bool(mods & shift)
        return False
