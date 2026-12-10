#!/usr/bin/env python3
"""Sona Bluetooth Pairing: an accessible Bluetooth pairing helper.

It registers itself with BlueZ as the pairing agent. When a device asks to
pair, it says the device name and code aloud (speech-dispatcher) and opens an
ordinary GTK window with Yes and No buttons, which screen readers can read.
Nothing is paired unless the person chooses Yes. Devices that were accepted
are marked as trusted, so they can reconnect by themselves later.

Test mode (no Bluetooth involved):  sona-bt-pair --test-dialog
"""
import subprocess
import sys

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

AGENT_PATH = "/org/sona/btpair"
CAPABILITY = "KeyboardDisplay"

AGENT_XML = """
<node>
  <interface name="org.bluez.Agent1">
    <method name="Release"/>
    <method name="RequestPinCode">
      <arg type="o" direction="in"/><arg type="s" direction="out"/>
    </method>
    <method name="DisplayPinCode">
      <arg type="o" direction="in"/><arg type="s" direction="in"/>
    </method>
    <method name="RequestPasskey">
      <arg type="o" direction="in"/><arg type="u" direction="out"/>
    </method>
    <method name="DisplayPasskey">
      <arg type="o" direction="in"/><arg type="u" direction="in"/>
      <arg type="q" direction="in"/>
    </method>
    <method name="RequestConfirmation">
      <arg type="o" direction="in"/><arg type="u" direction="in"/>
    </method>
    <method name="RequestAuthorization">
      <arg type="o" direction="in"/>
    </method>
    <method name="AuthorizeService">
      <arg type="o" direction="in"/><arg type="s" direction="in"/>
    </method>
    <method name="Cancel"/>
  </interface>
</node>
"""


def say(text):
    """Speak text aloud without waiting. Works even if the screen reader is busy."""
    try:
        subprocess.Popen(["spd-say", "-P", "important", text],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def spaced(code):
    """'123456' -> '1 2 3 4 5 6' so speech reads digit by digit."""
    return " ".join(str(code))


class Asker:
    """Shows one accessible question window at a time."""

    def __init__(self):
        self.dialog = None

    def close(self):
        if self.dialog is not None:
            self.dialog.destroy()
            self.dialog = None

    def _present(self, dialog):
        dialog.set_keep_above(True)
        dialog.set_urgency_hint(True)
        dialog.set_position(Gtk.WindowPosition.CENTER)
        dialog.show_all()
        win = dialog.get_window()
        ts = Gdk.CURRENT_TIME
        try:
            gi.require_version("GdkX11", "3.0")
            from gi.repository import GdkX11
            if isinstance(win, GdkX11.X11Window):
                ts = GdkX11.x11_get_server_time(win)
        except (ValueError, ImportError):
            pass
        dialog.present_with_time(ts)

    def yes_no(self, title, text, spoken, on_answer):
        self.close()
        d = Gtk.MessageDialog(message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.NONE, text=title)
        d.set_title(title)
        d.format_secondary_text(text)
        no = d.add_button("_No, refuse", Gtk.ResponseType.NO)
        yes = d.add_button("_Yes, pair", Gtk.ResponseType.YES)
        d.set_default_response(Gtk.ResponseType.YES)
        yes.grab_focus()
        no.get_accessible().set_description("Refuse this device")
        yes.get_accessible().set_description("Allow this device")

        def done(dlg, resp):
            if self.dialog is dlg:
                self.dialog = None
            dlg.destroy()
            on_answer(resp == Gtk.ResponseType.YES)

        d.connect("response", done)
        self.dialog = d
        say(spoken)
        self._present(d)

    def ask_text(self, title, text, spoken, default, digits_only, on_answer):
        self.close()
        d = Gtk.MessageDialog(message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.NONE, text=title)
        d.set_title(title)
        d.format_secondary_text(text)
        entry = Gtk.Entry()
        entry.set_text(default)
        entry.set_activates_default(True)
        if digits_only:
            entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
        label = Gtk.Label(label="_Code:", use_underline=True, xalign=0)
        label.set_mnemonic_widget(entry)
        box = d.get_message_area()
        box.pack_start(label, False, False, 0)
        box.pack_start(entry, False, False, 0)
        d.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        d.add_button("_Pair", Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)

        def done(dlg, resp):
            value = entry.get_text().strip()
            if self.dialog is dlg:
                self.dialog = None
            dlg.destroy()
            on_answer(value if resp == Gtk.ResponseType.OK and value else None)

        d.connect("response", done)
        self.dialog = d
        say(spoken)
        self._present(d)
        entry.grab_focus()

    def info(self, title, text, spoken):
        self.close()
        d = Gtk.MessageDialog(message_type=Gtk.MessageType.INFO,
                              buttons=Gtk.ButtonsType.NONE, text=title)
        d.set_title(title)
        d.format_secondary_text(text)
        d.add_button("_OK", Gtk.ResponseType.OK)

        def done(dlg, _resp):
            if self.dialog is dlg:
                self.dialog = None
            dlg.destroy()

        d.connect("response", done)
        self.dialog = d
        say(spoken)
        self._present(d)


class Agent:
    def __init__(self, bus):
        self.bus = bus
        self.asker = Asker()
        self.reg_id = None
        self.pending = None  # Gio.DBusMethodInvocation waiting for an answer
        self.accepted = set()  # device paths the person said yes to

    # ---------- BlueZ helpers ----------
    def device_name(self, path):
        try:
            res = self.bus.call_sync(
                "org.bluez", path, "org.freedesktop.DBus.Properties", "GetAll",
                GLib.Variant("(s)", ("org.bluez.Device1",)),
                GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 3000, None)
            props = res.unpack()[0]
            return props.get("Alias") or props.get("Name") or "A Bluetooth device"
        except GLib.Error:
            return "A Bluetooth device"

    def device_prop(self, path, name):
        try:
            res = self.bus.call_sync(
                "org.bluez", path, "org.freedesktop.DBus.Properties", "Get",
                GLib.Variant("(ss)", ("org.bluez.Device1", name)),
                GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 3000, None)
            return res.unpack()[0]
        except GLib.Error:
            return None

    def trust(self, path):
        try:
            self.bus.call_sync(
                "org.bluez", path, "org.freedesktop.DBus.Properties", "Set",
                GLib.Variant("(ssv)", ("org.bluez.Device1", "Trusted",
                                       GLib.Variant("b", True))),
                None, Gio.DBusCallFlags.NONE, 3000, None)
        except GLib.Error as e:
            print("could not trust", path, e.message, file=sys.stderr)

    def on_props_changed(self, _bus, _sender, path, _iface, _signal, params):
        iface, changed, _inv = params.unpack()
        if iface != "org.bluez.Device1" or path not in self.accepted:
            return
        if changed.get("Paired") is True:
            self.accepted.discard(path)
            self.trust(path)
            name = self.device_name(path)
            self.asker.close()
            say(f"Paired with {name}. It will reconnect by itself from now on.")

    # ---------- registration ----------
    def register(self):
        try:
            mgr = ("org.bluez", "/org/bluez", "org.bluez.AgentManager1")
            self.bus.call_sync(*mgr, "RegisterAgent",
                               GLib.Variant("(os)", (AGENT_PATH, CAPABILITY)),
                               None, Gio.DBusCallFlags.NONE, 5000, None)
            self.bus.call_sync(*mgr, "RequestDefaultAgent",
                               GLib.Variant("(o)", (AGENT_PATH,)),
                               None, Gio.DBusCallFlags.NONE, 5000, None)
            print("registered as default Bluetooth agent", file=sys.stderr)
        except GLib.Error as e:
            if "AlreadyExists" in e.message:
                # Already registered; just make sure we are the default.
                try:
                    self.bus.call_sync("org.bluez", "/org/bluez",
                                       "org.bluez.AgentManager1",
                                       "RequestDefaultAgent",
                                       GLib.Variant("(o)", (AGENT_PATH,)),
                                       None, Gio.DBusCallFlags.NONE, 5000, None)
                except GLib.Error:
                    pass
            else:
                print("could not register:", e.message, file=sys.stderr)

    def start(self):
        info = Gio.DBusNodeInfo.new_for_xml(AGENT_XML)
        self.reg_id = self.bus.register_object(
            AGENT_PATH, info.interfaces[0], self.on_call, None, None)
        self.bus.signal_subscribe(
            "org.bluez", "org.freedesktop.DBus.Properties", "PropertiesChanged",
            None, None, Gio.DBusSignalFlags.NONE, self.on_props_changed)
        # Register now, and again whenever bluetoothd restarts.
        Gio.bus_watch_name_on_connection(
            self.bus, "org.bluez", Gio.BusNameWatcherFlags.NONE,
            lambda *_: self.register(), None)
        # Blueman may start after us and grab the default; take it back.
        GLib.timeout_add_seconds(15, lambda: self.register() and False)

    # ---------- answering ----------
    def reject(self, inv, why="Rejected by user"):
        inv.return_dbus_error("org.bluez.Error.Rejected", why)

    def on_call(self, _bus, _sender, _path, _iface, method, params, inv):
        args = params.unpack()
        if method == "Release":
            inv.return_value(None)
        elif method == "Cancel":
            self.asker.close()
            self.pending = None
            say("Bluetooth pairing was cancelled.")
            inv.return_value(None)
        elif method == "RequestConfirmation":
            path, passkey = args
            code = f"{passkey:06d}"
            name = self.device_name(path)

            def answer(ok):
                if ok:
                    self.accepted.add(path)
                    inv.return_value(None)
                else:
                    say("Pairing refused.")
                    self.reject(inv)

            self.asker.yes_no(
                f"Pair with {name}?",
                f"{name} wants to pair with this computer.\n"
                f"Code: {code}\n"
                "Choose Yes only if the device shows the same code.",
                f"Bluetooth. {name} wants to pair. The code is {spaced(code)}. "
                "If your device shows the same code, press Enter for yes. "
                "Press Escape for no.",
                answer)
        elif method == "RequestAuthorization":
            path, = args
            name = self.device_name(path)

            def answer(ok):
                if ok:
                    self.accepted.add(path)
                    inv.return_value(None)
                else:
                    say("Pairing refused.")
                    self.reject(inv)

            self.asker.yes_no(
                f"Pair with {name}?",
                f"{name} wants to pair with this computer.",
                f"Bluetooth. {name} wants to pair. Press Enter for yes, "
                "Escape for no.", answer)
        elif method == "AuthorizeService":
            path, _uuid = args
            if self.device_prop(path, "Trusted") or self.device_prop(path, "Paired"):
                inv.return_value(None)
                return
            name = self.device_name(path)

            def answer(ok):
                if ok:
                    self.trust(path)
                    inv.return_value(None)
                else:
                    self.reject(inv)

            self.asker.yes_no(
                f"Allow {name}?",
                f"{name} wants to connect to this computer.",
                f"Bluetooth. {name} wants to connect. Press Enter for yes, "
                "Escape for no.", answer)
        elif method in ("RequestPinCode", "RequestPasskey"):
            path, = args
            name = self.device_name(path)
            digits = method == "RequestPasskey"

            def answer(value):
                if value is None:
                    say("Pairing cancelled.")
                    self.reject(inv, "Canceled")
                    return
                self.accepted.add(path)
                if digits:
                    try:
                        inv.return_value(GLib.Variant("(u)", (int(value),)))
                    except ValueError:
                        self.reject(inv, "Not a number")
                else:
                    inv.return_value(GLib.Variant("(s)", (value,)))

            self.asker.ask_text(
                f"Code for {name}",
                f"{name} needs a pairing code. Most headphones and speakers "
                "use 0000. Type the code from the device, then press Enter.",
                f"Bluetooth. {name} needs a pairing code. The box says 0 0 0 0. "
                "Press Enter to use it, or type another code.",
                "0000", digits, answer)
        elif method in ("DisplayPinCode", "DisplayPasskey"):
            path, code = args[0], args[1]
            code = str(code) if method == "DisplayPinCode" else f"{code:06d}"
            name = self.device_name(path)
            if method == "DisplayPasskey" and len(args) > 2 and args[2] > 0:
                inv.return_value(None)  # progress update while typing
                return
            self.accepted.add(path)
            self.asker.info(
                f"Type this code on {name}",
                f"Type {code} on {name}, then press Enter on that device.",
                f"Bluetooth. Type this code on {name}: {spaced(code)}. "
                "Then press Enter on that device.")
            inv.return_value(None)
        else:
            inv.return_dbus_error("org.bluez.Error.NotSupported", method)


def test_dialog():
    """Show the question window once, without Bluetooth, and print the answer."""
    a = Asker()

    def answered(ok):
        print("ANSWER", "yes" if ok else "no", flush=True)
        Gtk.main_quit()

    a.yes_no("Pair with Test Phone?",
             "Test Phone wants to pair with this computer.\nCode: 123456\n"
             "Choose Yes only if the device shows the same code.",
             "This is a test of the Bluetooth pairing window.", answered)
    Gtk.main()


def main():
    if "--test-dialog" in sys.argv:
        test_dialog()
        return
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    agent = Agent(bus)
    agent.start()
    Gtk.main()


if __name__ == "__main__":
    main()
