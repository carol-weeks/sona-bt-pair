#!/usr/bin/env python3
"""Sona Bluetooth Pairing: an accessible Bluetooth pairing helper.

It registers itself with BlueZ as the pairing agent. When a device asks to
pair, it says the device name and code aloud (speech-dispatcher) and opens an
ordinary GTK window with Yes and No buttons, which screen readers can read.
Nothing is paired unless the person chooses Yes. Devices that were accepted
are marked as trusted, so they can reconnect by themselves later.

It also has a window (sona-bt-pair --window) with two sections:
"Pair a new device", and "Your phone on this computer", which shows the
phone screen here and lets this keyboard control the phone (phone_link.py).

Test mode (no Bluetooth involved):  sona-bt-pair --test-dialog
"""
import os
import subprocess
import sys

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
for _lib in (os.path.join(HERE, "..", "lib", "sona-bt-pair"), HERE):
    if os.path.exists(os.path.join(_lib, "phone_link.py")):
        sys.path.insert(0, _lib)
        break
import phone_link  # noqa: E402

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


AGENT_PATTERN = r"sona-bt-pair(-wrapped|\.py)?$"


def ensure_agent():
    """Start the background pairing helper if it is not running."""
    if os.environ.get("SONA_BT_TEST"):
        return
    uid = str(os.getuid())
    if subprocess.run(["pgrep", "-u", uid, "-f", AGENT_PATTERN],
                      stdout=subprocess.DEVNULL).returncode == 0:
        return
    wrapper = os.path.join(HERE, "sona-bt-pair")
    if os.path.exists(wrapper) and os.path.realpath(wrapper) != \
            os.path.realpath(__file__):
        cmd = [wrapper]
    else:
        cmd = [sys.executable, os.path.realpath(__file__)]
    subprocess.Popen(["setsid", "-f"] + cmd, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


PHONE_HELP = """How to use your phone on this computer

Phone keyboard: control your phone from this keyboard
1. Choose "Start phone keyboard".
2. On your phone, open Settings, then Bluetooth. Under Other Devices, choose "Sona Keyboard".
3. You will hear a code. If your phone shows the same code, press Enter here to say yes, and allow it on your phone too.
4. Move to the "Phone keyboard" button and press keys. They go to your phone.
After the first time, the phone connects by itself when you start the phone keyboard.

Keys in the phone keyboard area:
Everything you type goes to the phone. Alt is the phone's Option key. The Windows key is its Command key. VoiceOver keys are Control plus Alt. Escape goes back.
F1: hear this list of keys.
F2: previous item. F3: next item.
F4: activate, like a double tap.
F5: Home screen. F6: app switcher.
F7: read from the top. F8: read from here.
F9: volume down. F10: volume up. F11: play or pause.
F12: leave the phone keyboard area.

Phone screen and sound
1. Choose "Start phone screen and sound". Your phone and this computer must be on the same Wi-Fi.
2. On your iPhone, open Control Center, choose Screen Mirroring, then choose "Sona Computer".
3. The phone screen shows in a window here, and the phone sound, including VoiceOver, plays through this computer.
To stop, choose "Stop phone screen and sound", or stop Screen Mirroring on the phone.
"""


class MainWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="Sona Bluetooth Pairing")
        self.set_default_size(560, 480)
        self.set_border_width(12)
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.keyboard = phone_link.PhoneKeyboard(self.bus, self.status)
        self.mirror = phone_link.ScreenMirror(self.status)
        self.connect("destroy", self.on_destroy)
        self.connect("key-press-event", self.on_key, True)
        self.connect("key-release-event", self.on_key, False)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add(outer)

        # ----- Section 1: pairing -----
        pair_frame = Gtk.Frame(label="Pair a new device")
        pair_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        pair_box.set_border_width(8)
        pair_frame.add(pair_box)
        self.pair_button = Gtk.Button.new_with_mnemonic("Get _ready to pair")
        self.pair_button.get_accessible().set_description(
            "Turns Bluetooth on and makes this computer visible for 3 minutes")
        self.pair_button.connect("clicked", self.on_pair)
        pair_box.pack_start(self.pair_button, False, False, 0)
        outer.pack_start(pair_frame, False, False, 0)

        # ----- Section 2: phone on computer -----
        phone_frame = Gtk.Frame(label="Your phone on this computer")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(8)
        phone_frame.add(box)
        self.screen_button = Gtk.Button.new_with_mnemonic(
            "Start phone _screen and sound")
        self.screen_button.get_accessible().set_description(
            "Lets your iPhone show its screen and play its sound on this "
            "computer, with Screen Mirroring")
        self.screen_button.connect("clicked", self.on_screen)
        self.kbd_button = Gtk.Button.new_with_mnemonic("Start phone _keyboard")
        self.kbd_button.get_accessible().set_description(
            "Makes this computer a Bluetooth keyboard for your phone")
        self.kbd_button.connect("clicked", self.on_keyboard)
        self.area = Gtk.Button(
            label="Phone keyboard. Keys you press here go to your phone. "
                  "F1 for help, F12 to leave.")
        self.area.get_accessible().set_name(
            "Phone keyboard. Keys you press here go to your phone. "
            "F1 for help, F12 to leave.")
        self.area.set_sensitive(False)
        self.area.connect("focus-out-event", lambda *_: self.keyboard.release_all())
        help_button = Gtk.Button.new_with_mnemonic("_How to use this")
        help_button.connect("clicked", self.on_help)
        self.status_label = Gtk.Label(xalign=0)
        self.status_label.set_line_wrap(True)
        self.status_label.set_selectable(True)
        for w in (self.screen_button, self.kbd_button, self.area, help_button,
                  self.status_label):
            box.pack_start(w, False, False, 0)
        outer.pack_start(phone_frame, True, True, 0)

        close = Gtk.Button.new_with_mnemonic("_Close")
        close.connect("clicked", lambda *_: self.destroy())
        outer.pack_end(close, False, False, 0)

        self.status("Phone screen and phone keyboard are off.", False)
        self.show_all()
        self.pair_button.grab_focus()

    # ---------- helpers ----------
    def status(self, text, speak):
        self.status_label.set_text(text)
        if speak:
            say(text)

    # ---------- buttons ----------
    def on_pair(self, _btn):
        now = os.path.join(HERE, "sona-bt-pair-now")
        if os.path.exists(now):
            subprocess.Popen([now], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        else:
            say("The pair now command is missing.")

    def on_screen(self, _btn):
        if self.mirror.running:
            self.mirror.stop()
            self.screen_button.set_label("Start phone _screen and sound")
            return
        err = self.mirror.start()
        if err:
            self.status(err, True)
            return
        self.screen_button.set_label("Stop phone _screen and sound")
        self.status("Phone screen and sound are on. On your iPhone, open "
                    "Control Center, choose Screen Mirroring, then Sona "
                    "Computer.", True)

    def on_keyboard(self, _btn):
        if self.keyboard.running:
            self.keyboard.stop()
            self.kbd_button.set_label("Start phone _keyboard")
            self.area.set_sensitive(False)
            self.status("Phone keyboard is off.", True)
            return
        self.kbd_button.set_sensitive(False)

        def started(err):
            self.kbd_button.set_sensitive(True)
            if err:
                self.status(err, True)
                return
            self.kbd_button.set_label("Stop phone _keyboard")
            self.area.set_sensitive(True)
            self.status("Phone keyboard is on. If this is the first time, "
                        "open Bluetooth settings on your phone and choose "
                        "Sona Keyboard. Otherwise wait for the phone to "
                        "connect.", True)

        self.keyboard.start(started)

    def on_help(self, _btn):
        d = Gtk.Dialog(title="How to use your phone on this computer",
                       transient_for=self, modal=True)
        d.set_default_size(520, 520)
        d.add_button("_Close", Gtk.ResponseType.CLOSE)
        view = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD)
        view.set_cursor_visible(True)
        view.get_buffer().set_text(PHONE_HELP)
        view.get_accessible().set_name("Help")
        scroll = Gtk.ScrolledWindow()
        scroll.add(view)
        d.get_content_area().pack_start(scroll, True, True, 0)
        d.show_all()
        view.grab_focus()
        d.run()
        d.destroy()

    # ---------- the phone keyboard area ----------
    def on_key(self, _win, event, down):
        if self.get_focus() is not self.area or not self.keyboard.running:
            return False
        name = Gdk.keyval_name(event.keyval) or ""
        code = event.hardware_keycode - 8   # X key code -> Linux key code
        if name == "F12":
            if down:
                self.keyboard.release_all()
                self.kbd_button.grab_focus()
            return True
        if name == "F1":
            if down:
                say(phone_link.HELP_TEXT)
            return True
        if name in phone_link.SHORTCUTS:
            if down:
                if self.keyboard.shortcut(name):
                    say(phone_link.SHORTCUTS[name][0])
                else:
                    say("The phone is not connected yet.")
            return True
        if not self.keyboard.connected:
            if down and not event.is_modifier:
                say("The phone is not connected yet.")
            return True
        if down:
            self.keyboard.key_down(code)
        else:
            self.keyboard.key_up(code)
        return True

    def on_destroy(self, _win):
        self.keyboard.stop()
        self.mirror.stop()
        Gtk.main_quit()


def run_window():
    ensure_agent()
    MainWindow()
    Gtk.main()


def test_keyboard(seconds):
    """Register the phone keyboard with BlueZ for a few seconds, then stop."""
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    kb = phone_link.PhoneKeyboard(bus, lambda t, _s: print("STATUS", t))
    loop = GLib.MainLoop()
    kb.start(lambda err: print("START", err or "ok", flush=True))

    def finish():
        kb.stop()
        print("STOPPED", flush=True)
        loop.quit()
        return False

    GLib.timeout_add_seconds(seconds, finish)
    loop.run()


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
    if "--window" in sys.argv:
        run_window()
        return
    if "--test-keyboard" in sys.argv:
        test_keyboard(5)
        return
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    agent = Agent(bus)
    agent.start()
    Gtk.main()


if __name__ == "__main__":
    main()
