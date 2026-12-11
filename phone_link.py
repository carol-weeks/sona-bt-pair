"""Phone on Computer: show the phone screen here and control the phone
from this computer's keyboard.

Two parts:

* PhoneKeyboard makes this computer act as a Bluetooth keyboard (Bluetooth
  Low Energy, "HID over GATT"). The phone pairs with it like any wireless
  keyboard. Every key pressed in the Phone keyboard area is sent to the
  phone. With VoiceOver (iPhone) or TalkBack (Android) this is enough to do
  almost everything on the phone. It talks to BlueZ over D-Bus only, so no
  system change and no root is needed.

* AndroidMirror runs scrcpy for Android phones: the screen in a window,
  the phone sound here (Android 11 and newer), and full control with this
  keyboard. It connects by USB cable or Wi-Fi (adb, USB debugging).

* ScreenMirror runs UxPlay, an AirPlay receiver. On an iPhone, Screen
  Mirroring then shows the phone screen in a window here and plays the
  phone sound (including VoiceOver speech) through this computer.
"""
import os
import shutil
import signal
import subprocess

from gi.repository import Gio, GLib

KBD_PATH = "/org/sona/phonekbd"
ADV_PATH = "/org/sona/phoneadv"
KEYBOARD_NAME = "Sona Keyboard"
SCREEN_NAME = "Sona Computer"

# ---------------------------------------------------------------------------
# HID report map: keyboard (report 1, with LED output) and consumer keys
# (report 2: volume, play, home).
REPORT_MAP = bytes([
    0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x85, 0x01,
    0x05, 0x07, 0x19, 0xE0, 0x29, 0xE7, 0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x08, 0x81, 0x02,             # 8 modifier bits
    0x95, 0x01, 0x75, 0x08, 0x81, 0x01,             # reserved byte
    0x95, 0x05, 0x75, 0x01, 0x05, 0x08, 0x19, 0x01, 0x29, 0x05,
    0x91, 0x02,                                     # 5 LEDs
    0x95, 0x01, 0x75, 0x03, 0x91, 0x01,             # LED padding
    0x95, 0x06, 0x75, 0x08, 0x15, 0x00, 0x25, 0x65,
    0x05, 0x07, 0x19, 0x00, 0x29, 0x65, 0x81, 0x00,  # 6 key slots
    0xC0,
    0x05, 0x0C, 0x09, 0x01, 0xA1, 0x01, 0x85, 0x02,
    0x15, 0x00, 0x26, 0xFF, 0x03, 0x19, 0x00, 0x2A, 0xFF, 0x03,
    0x75, 0x10, 0x95, 0x01, 0x81, 0x00,             # one 16-bit usage
    0xC0,
])
KBD_REPORT_ID = 1
CONSUMER_REPORT_ID = 2

# Consumer usages
VOLUME_UP = 0xE9
VOLUME_DOWN = 0xEA
PLAY_PAUSE = 0xCD

# Modifier bits
L_CTRL, L_SHIFT, L_ALT, L_GUI = 0x01, 0x02, 0x04, 0x08
R_CTRL, R_SHIFT, R_ALT, R_GUI = 0x10, 0x20, 0x40, 0x80
VO = L_CTRL | L_ALT  # VoiceOver keys: Control + Option

# Linux evdev key code -> modifier bit. The Windows key is the phone's
# Command key, Alt is Option.
EVDEV_MODIFIERS = {29: L_CTRL, 42: L_SHIFT, 56: L_ALT, 125: L_GUI,
                   97: R_CTRL, 54: R_SHIFT, 100: R_ALT, 126: R_GUI}


def _build_keymap():
    m = {}
    letters = {16: "q", 17: "w", 18: "e", 19: "r", 20: "t", 21: "y",
               22: "u", 23: "i", 24: "o", 25: "p", 30: "a", 31: "s",
               32: "d", 33: "f", 34: "g", 35: "h", 36: "j", 37: "k",
               38: "l", 44: "z", 45: "x", 46: "c", 47: "v", 48: "b",
               49: "n", 50: "m"}
    for code, ch in letters.items():
        m[code] = 0x04 + ord(ch) - ord("a")
    for i in range(9):          # 1..9 are evdev 2..10
        m[2 + i] = 0x1E + i
    m[11] = 0x27                # 0
    m.update({1: 0x29, 12: 0x2D, 13: 0x2E, 14: 0x2A, 15: 0x2B, 26: 0x2F,
              27: 0x30, 28: 0x28, 39: 0x33, 40: 0x34, 41: 0x35, 43: 0x31,
              51: 0x36, 52: 0x37, 53: 0x38, 57: 0x2C, 58: 0x39, 86: 0x64,
              # navigation
              102: 0x4A, 103: 0x52, 104: 0x4B, 105: 0x50, 106: 0x4F,
              107: 0x4D, 108: 0x51, 109: 0x4E, 110: 0x49, 111: 0x4C,
              99: 0x46, 70: 0x47, 119: 0x48, 127: 0x65,
              # keypad
              69: 0x53, 98: 0x54, 55: 0x55, 74: 0x56, 78: 0x57, 96: 0x58,
              79: 0x59, 80: 0x5A, 81: 0x5B, 75: 0x5C, 76: 0x5D, 77: 0x5E,
              71: 0x5F, 72: 0x60, 73: 0x61, 82: 0x62, 83: 0x63})
    return m


EVDEV_TO_HID = _build_keymap()

# HID usages used by the shortcut keys
H_LEFT, H_RIGHT, H_SPACE, H_ENTER = 0x50, 0x4F, 0x2C, 0x28
H_A, H_B, H_H, H_R, H_BACKSPACE = 0x04, 0x05, 0x0B, 0x15, 0x2A
TB = L_ALT  # TalkBack key in TalkBack's default keymap

PHONES = ("iphone", "android")

# F keys in the Phone keyboard area run these phone commands instead of
# being sent as F keys. The desktop and the screen reader take some of the
# real screen reader key combinations (Control+Alt+arrows switch
# workspaces), so these always work. The same F key does the same job on
# both kinds of phone.
#   key name -> (spoken name, list of (modifiers, key) taps, consumer usage)
SHORTCUTS_BY_PHONE = {
    # VoiceOver keyboard commands (VO = Control + Option).
    "iphone": {
        "F2": ("Previous item", [(VO, H_LEFT)], None),
        "F3": ("Next item", [(VO, H_RIGHT)], None),
        "F4": ("Activate, like a double tap", [(VO, H_SPACE)], None),
        "F5": ("Home screen", [(VO, H_H)], None),
        "F6": ("App switcher", [(VO, H_H), (VO, H_H)], None),
        "F7": ("Read from the top", [(VO, H_B)], None),
        "F8": ("Read from here", [(VO, H_A)], None),
        "F9": ("Volume down", [], VOLUME_DOWN),
        "F10": ("Volume up", [], VOLUME_UP),
        "F11": ("Play or pause", [], PLAY_PAUSE),
    },
    # TalkBack default keymap (TalkBack key = Alt), from Google's
    # "Use TalkBack keyboard shortcuts" page.
    "android": {
        "F2": ("Previous item", [(TB, H_LEFT)], None),
        "F3": ("Next item", [(TB, H_RIGHT)], None),
        "F4": ("Activate, like a double tap", [(TB, H_ENTER)], None),
        "F5": ("Home screen", [(TB | L_CTRL, H_H)], None),
        "F6": ("Recent apps", [(TB | L_CTRL, H_R)], None),
        "F7": ("Read from the top", [(TB | L_CTRL, H_ENTER)], None),
        "F8": ("Read from here", [(TB | L_CTRL | L_SHIFT, H_ENTER)], None),
        "F9": ("Volume down", [], VOLUME_DOWN),
        "F10": ("Volume up", [], VOLUME_UP),
        "F11": ("Play or pause", [], PLAY_PAUSE),
    },
}
SHORTCUTS = SHORTCUTS_BY_PHONE["iphone"]

_COMMON_F_KEYS = (
    "F1: this help. "
    "F2: previous item. F3: next item. F4: activate, like a double tap. "
    "F5: Home screen. F6: {f6}. "
    "F7: read from the top. F8: read from here. "
    "F9: volume down. F10: volume up. F11: play or pause. "
    "F12: leave the phone keyboard."
)
HELP_BY_PHONE = {
    "iphone": (
        "Phone keyboard keys for iPhone. "
        "Everything you type here goes to your phone. "
        "Alt is the phone's Option key and the Windows key is its Command "
        "key. VoiceOver keys are Control plus Alt. Escape goes back. "
        + _COMMON_F_KEYS.format(f6="app switcher")),
    "android": (
        "Phone keyboard keys for Android. "
        "Everything you type here goes to your phone. "
        "The TalkBack key is Alt. Escape goes back. "
        + _COMMON_F_KEYS.format(f6="recent apps")),
}
HELP_TEXT = HELP_BY_PHONE["iphone"]

# ---------------------------------------------------------------------------
GATT_XML = """
<node>
  <interface name="org.freedesktop.DBus.ObjectManager">
    <method name="GetManagedObjects">
      <arg type="a{oa{sa{sv}}}" direction="out"/>
    </method>
  </interface>
  <interface name="org.bluez.GattService1">
    <property name="UUID" type="s" access="read"/>
    <property name="Primary" type="b" access="read"/>
  </interface>
  <interface name="org.bluez.GattCharacteristic1">
    <method name="ReadValue">
      <arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/>
    </method>
    <method name="WriteValue">
      <arg type="ay" direction="in"/><arg type="a{sv}" direction="in"/>
    </method>
    <method name="StartNotify"/>
    <method name="StopNotify"/>
    <property name="UUID" type="s" access="read"/>
    <property name="Service" type="o" access="read"/>
    <property name="Flags" type="as" access="read"/>
  </interface>
  <interface name="org.bluez.GattDescriptor1">
    <method name="ReadValue">
      <arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/>
    </method>
    <property name="UUID" type="s" access="read"/>
    <property name="Characteristic" type="o" access="read"/>
    <property name="Flags" type="as" access="read"/>
  </interface>
  <interface name="org.bluez.LEAdvertisement1">
    <method name="Release"/>
    <property name="Type" type="s" access="read"/>
    <property name="ServiceUUIDs" type="as" access="read"/>
    <property name="Appearance" type="q" access="read"/>
    <property name="LocalName" type="s" access="read"/>
    <property name="Discoverable" type="b" access="read"/>
  </interface>
</node>
"""
_NODE = Gio.DBusNodeInfo.new_for_xml(GATT_XML)
IFACE = {i.name: i for i in _NODE.interfaces}


def uuid16(n):
    return f"0000{n:04x}-0000-1000-8000-00805f9b34fb"


class _Attr:
    """One GATT service, characteristic or descriptor."""

    def __init__(self, path, iface, props, value=b"", read=None, write=None):
        self.path = path
        self.iface = iface
        self.props = props          # name -> GLib.Variant
        self.value = value
        self.read = read            # optional function returning bytes
        self.write = write          # optional function taking bytes
        self.notifying = False


class PhoneKeyboard:
    """This computer as a Bluetooth keyboard for a phone.

    on_status(text, speak) is called when something changes.
    """

    def __init__(self, bus, on_status):
        self.bus = bus
        self.on_status = on_status
        self.attrs = {}
        self.reg_ids = []
        self.running = False
        self.connected = False
        self.adapter = None
        self.leds = 0
        self.phone = "iphone"      # which F key commands to send
        self.mods = 0
        self.keys = []             # pressed HID usages, in order
        self.kbd_input = None
        self.consumer_input = None
        self._build()

    # ---------- GATT tree ----------
    def _add(self, attr):
        self.attrs[attr.path] = attr
        return attr

    def _service(self, n, uuid):
        path = f"{KBD_PATH}/service{n}"
        self._add(_Attr(path, "org.bluez.GattService1", {
            "UUID": GLib.Variant("s", uuid16(uuid)),
            "Primary": GLib.Variant("b", True)}))
        return path

    def _char(self, svc, n, uuid, flags, value=b"", read=None, write=None):
        path = f"{svc}/char{n}"
        return self._add(_Attr(path, "org.bluez.GattCharacteristic1", {
            "UUID": GLib.Variant("s", uuid16(uuid)),
            "Service": GLib.Variant("o", svc),
            "Flags": GLib.Variant("as", flags)}, value, read, write))

    def _desc(self, char, n, uuid, value):
        path = f"{char.path}/desc{n}"
        return self._add(_Attr(path, "org.bluez.GattDescriptor1", {
            "UUID": GLib.Variant("s", uuid16(uuid)),
            "Characteristic": GLib.Variant("o", char.path),
            "Flags": GLib.Variant("as", ["read"])}, value))

    def _build(self):
        hid = self._service(0, 0x1812)
        self._char(hid, 0, 0x2A4A, ["read"], bytes([0x11, 0x01, 0x00, 0x02]))
        self._char(hid, 1, 0x2A4B, ["read", "encrypt-read"], REPORT_MAP)
        self._char(hid, 2, 0x2A4E, ["read", "write-without-response"],
                   bytes([0x01]))
        self._char(hid, 3, 0x2A4C, ["write-without-response"], bytes([0]))
        self.kbd_input = self._char(
            hid, 4, 0x2A4D, ["read", "notify", "encrypt-read"], bytes(8))
        self._desc(self.kbd_input, 0, 0x2908, bytes([KBD_REPORT_ID, 1]))
        leds = self._char(
            hid, 5, 0x2A4D,
            ["read", "write", "write-without-response", "encrypt-read",
             "encrypt-write"], bytes(1), write=self._set_leds)
        self._desc(leds, 0, 0x2908, bytes([KBD_REPORT_ID, 2]))
        self.consumer_input = self._char(
            hid, 6, 0x2A4D, ["read", "notify", "encrypt-read"], bytes(2))
        self._desc(self.consumer_input, 0, 0x2908,
                   bytes([CONSUMER_REPORT_ID, 1]))
        bat = self._service(1, 0x180F)
        self._char(bat, 0, 0x2A19, ["read", "notify"], bytes([100]))

    def _set_leds(self, data):
        if data:
            self.leds = data[0]

    # ---------- D-Bus object callbacks ----------
    def _managed_objects(self):
        out = {}
        for path, a in self.attrs.items():
            out[path] = {a.iface: dict(a.props)}
        return GLib.Variant("(a{oa{sa{sv}}})", (out,))

    def _on_call(self, _bus, _sender, path, iface, method, params, inv):
        if iface == "org.freedesktop.DBus.ObjectManager":
            inv.return_value(self._managed_objects())
            return
        if iface == "org.bluez.LEAdvertisement1":
            inv.return_value(None)      # Release
            return
        a = self.attrs.get(path)
        if a is None:
            inv.return_dbus_error("org.bluez.Error.Failed", "No such object")
            return
        if method == "ReadValue":
            value = a.read() if a.read else a.value
            opts = params.unpack()[0]
            offset = int(opts.get("offset", 0))
            inv.return_value(GLib.Variant("(ay)", (bytes(value[offset:]),)))
        elif method == "WriteValue":
            data = bytes(params.unpack()[0])
            if a.write:
                a.write(data)
            a.value = data
            inv.return_value(None)
        elif method == "StartNotify":
            a.notifying = True
            inv.return_value(None)
            if a is self.kbd_input and not self.connected:
                self.connected = True
                self.on_status("Phone keyboard is connected. Keys you press "
                               "in the phone keyboard area go to your phone.",
                               True)
        elif method == "StopNotify":
            a.notifying = False
            inv.return_value(None)
            if a is self.kbd_input and self.connected:
                self.connected = False
                self.on_status("Phone keyboard disconnected.", True)
        else:
            inv.return_dbus_error("org.bluez.Error.NotSupported", method)

    def _on_get(self, _bus, _sender, path, iface, prop):
        if path == ADV_PATH:
            return {
                "Type": GLib.Variant("s", "peripheral"),
                "ServiceUUIDs": GLib.Variant("as", [uuid16(0x1812)]),
                "Appearance": GLib.Variant("q", 0x03C1),   # keyboard
                "LocalName": GLib.Variant("s", KEYBOARD_NAME),
                "Discoverable": GLib.Variant("b", True),
            }[prop]
        return self.attrs[path].props[prop]

    # ---------- start / stop ----------
    def _find_adapter(self):
        res = self.bus.call_sync(
            "org.bluez", "/", "org.freedesktop.DBus.ObjectManager",
            "GetManagedObjects", None, GLib.VariantType("(a{oa{sa{sv}}})"),
            Gio.DBusCallFlags.NONE, 5000, None)
        for path, ifaces in res.unpack()[0].items():
            if "org.bluez.GattManager1" in ifaces and \
               "org.bluez.LEAdvertisingManager1" in ifaces:
                return path, ifaces["org.bluez.Adapter1"].get("Powered")
        return None, False

    def start(self, done):
        """Start, then call done(None) on success, or done(sentence)."""
        if self.running:
            done(None)
            return
        try:
            self.adapter, powered = self._find_adapter()
        except GLib.Error:
            done("Bluetooth is not running on this computer.")
            return
        if not self.adapter:
            done("No Bluetooth adapter that can act as a keyboard was found.")
            return
        if not powered:
            try:
                self.bus.call_sync(
                    "org.bluez", self.adapter, "org.freedesktop.DBus.Properties",
                    "Set", GLib.Variant("(ssv)", ("org.bluez.Adapter1", "Powered",
                                                  GLib.Variant("b", True))),
                    None, Gio.DBusCallFlags.NONE, 5000, None)
            except GLib.Error:
                done("Bluetooth is switched off and could not be turned on.")
                return
        self.reg_ids.append(self.bus.register_object(
            KBD_PATH, IFACE["org.freedesktop.DBus.ObjectManager"],
            self._on_call, None, None))
        for path, a in self.attrs.items():
            self.reg_ids.append(self.bus.register_object(
                path, IFACE[a.iface], self._on_call, self._on_get, None))
        self.reg_ids.append(self.bus.register_object(
            ADV_PATH, IFACE["org.bluez.LEAdvertisement1"],
            self._on_call, self._on_get, None))
        # BlueZ calls back into this program while registering, so these
        # calls must not block the main loop.
        steps = [("org.bluez.GattManager1", "RegisterApplication", KBD_PATH),
                 ("org.bluez.LEAdvertisingManager1", "RegisterAdvertisement",
                  ADV_PATH)]

        def next_step(bus=None, res=None):
            if res is not None:
                try:
                    bus.call_finish(res)
                except GLib.Error as e:
                    self.stop()
                    done("The phone keyboard could not start: " + e.message)
                    return
            if not steps:
                self.running = True
                done(None)
                return
            iface, method, path = steps.pop(0)
            self.bus.call("org.bluez", self.adapter, iface, method,
                          GLib.Variant("(oa{sv})", (path, {})), None,
                          Gio.DBusCallFlags.NONE, 15000, None, next_step)

        next_step()

    def stop(self):
        self.release_all()
        if self.adapter:
            for iface, method, path in (
                    ("org.bluez.LEAdvertisingManager1", "UnregisterAdvertisement",
                     ADV_PATH),
                    ("org.bluez.GattManager1", "UnregisterApplication",
                     KBD_PATH)):
                self.bus.call("org.bluez", self.adapter, iface, method,
                              GLib.Variant("(o)", (path,)), None,
                              Gio.DBusCallFlags.NONE, 5000, None, None)
        for rid in self.reg_ids:
            self.bus.unregister_object(rid)
        self.reg_ids = []
        for a in self.attrs.values():
            a.notifying = False
        self.running = False
        self.connected = False

    # ---------- sending keys ----------
    def _notify(self, attr, data):
        attr.value = bytes(data)
        if not attr.notifying:
            return False
        self.bus.emit_signal(
            None, attr.path, "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            GLib.Variant("(sa{sv}as)", ("org.bluez.GattCharacteristic1",
                                        {"Value": GLib.Variant("ay", attr.value)},
                                        [])))
        return True

    def _send_keys(self, mods, keys):
        report = bytes([mods, 0]) + bytes(keys[:6]) + bytes(6 - len(keys[:6]))
        return self._notify(self.kbd_input, report)

    def key_down(self, evdev_code):
        """A real key went down. Returns False if it is not sent."""
        if evdev_code in EVDEV_MODIFIERS:
            self.mods |= EVDEV_MODIFIERS[evdev_code]
        elif evdev_code in EVDEV_TO_HID:
            usage = EVDEV_TO_HID[evdev_code]
            if usage in self.keys:
                return True             # key repeat; the phone repeats itself
            self.keys.append(usage)
        else:
            return False
        return self._send_keys(self.mods, self.keys)

    def key_up(self, evdev_code):
        if evdev_code in EVDEV_MODIFIERS:
            self.mods &= ~EVDEV_MODIFIERS[evdev_code]
        elif evdev_code in EVDEV_TO_HID:
            usage = EVDEV_TO_HID[evdev_code]
            if usage in self.keys:
                self.keys.remove(usage)
        else:
            return False
        return self._send_keys(self.mods, self.keys)

    def release_all(self):
        self.mods = 0
        self.keys = []
        if self.kbd_input is not None:
            self._send_keys(0, [])
            self._notify(self.consumer_input, bytes(2))

    def shortcut(self, name):
        """Run one of SHORTCUTS. Returns False if the phone is not connected."""
        _spoken, taps, consumer = SHORTCUTS_BY_PHONE[self.phone][name]
        if not self.connected:
            return False
        steps = []
        for mods, key in taps:
            steps.append(lambda m=mods, k=key: self._send_keys(m, [k]))
            steps.append(lambda: self._send_keys(self.mods, self.keys))
        if consumer is not None:
            steps.append(lambda: self._notify(self.consumer_input,
                                              consumer.to_bytes(2, "little")))
            steps.append(lambda: self._notify(self.consumer_input, bytes(2)))

        def run_next():
            if steps:
                steps.pop(0)()
            return bool(steps)

        run_next()
        if steps:
            GLib.timeout_add(60, run_next)
        return True


# ---------------------------------------------------------------------------
class ScreenMirror:
    """Runs UxPlay so an iPhone can mirror its screen and sound here.

    on_status(text, speak) is called when something changes.
    """

    def __init__(self, on_status):
        self.on_status = on_status
        self.proc = None
        self.output = []
        self.stopping = False

    @staticmethod
    def available():
        return shutil.which("uxplay") is not None

    @property
    def running(self):
        return self.proc is not None

    def start(self):
        if self.proc is not None:
            return None
        if not self.available():
            return "The screen mirroring program UxPlay is not installed."
        self.output = []
        self.stopping = False
        # -nh: do not add "@hostname" to the name. -p: use fixed network
        # ports, so the firewall can allow them. -nc: keep running when
        # the phone disconnects.
        cmd = ["uxplay", "-n", SCREEN_NAME, "-nh", "-p", "-nc"]
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            self.proc = None
            return f"Screen mirroring could not start: {e}"
        GLib.io_add_watch(self.proc.stdout.fileno(),
                          GLib.IO_IN | GLib.IO_HUP, self._on_output)
        return None

    def _on_output(self, fd, cond):
        line = b""
        if cond & GLib.IO_IN:
            try:
                line = os.read(fd, 4096)
            except OSError:
                line = b""
        if line:
            text = line.decode("utf-8", "replace")
            self.output.append(text)
            self.output = self.output[-50:]
            low = text.lower()
            if "connection request from" in low or "accepted ipv4 client" in low:
                self.on_status("Your phone is connected to the screen "
                               "mirror.", True)
            return True
        # The program ended.
        proc, self.proc = self.proc, None
        if proc is not None:
            code = proc.wait()
            log = "".join(self.output).lower()
            if self.stopping:
                self.on_status("Phone screen and sound are off.", True)
            elif "avahi" in log or "dns-sd" in log or "dns_sd" in log:
                self.on_status(
                    "Phone screen could not start. This computer needs a "
                    "one-time system setting so phones can find it. Ask for "
                    "AirPlay to be allowed in the system settings.", True)
            else:
                self.on_status(f"Phone screen stopped (code {code}).", True)
        return False

    def stop(self):
        if self.proc is None:
            return
        self.stopping = True
        try:
            # Only the process group this program started itself.
            os.killpg(self.proc.pid, signal.SIGTERM)
        except OSError:
            pass


# ---------------------------------------------------------------------------
ANDROID_WINDOW = "Android phone"


def adb(*args, timeout=20):
    """Run adb and return (ok, output text)."""
    try:
        r = subprocess.run(["adb", *args], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return r.returncode == 0, r.stdout.decode("utf-8", "replace")


def adb_devices():
    """List of (serial, state) for phones adb can see."""
    ok, out = adb("devices")
    if not ok:
        return []
    found = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and not line.startswith("*"):
            found.append((parts[0], parts[1]))
    return found


def wifi_pair(pair_address, code, connect_address):
    """Wireless debugging (Android 11 and newer). Returns None or a sentence."""
    ok, out = adb("pair", pair_address, code)
    if not ok or "success" not in out.lower():
        return ("Pairing over Wi-Fi did not work. Check the pairing code, "
                "and the IP address and port from the pairing screen.")
    ok, out = adb("connect", connect_address)
    if not ok or "connected" not in out.lower() or "cannot" in out.lower():
        return ("Paired, but could not connect. Check the IP address and "
                "port shown on the Wireless debugging screen.")
    return None


class AndroidMirror:
    """Runs scrcpy: the Android phone's screen in a window here, its sound
    through this computer, and full control with this keyboard and mouse.

    on_status(text, speak) is called when something changes.
    """

    def __init__(self, on_status):
        self.on_status = on_status
        self.proc = None
        self.output = []
        self.stopping = False

    @staticmethod
    def available():
        return shutil.which("scrcpy") is not None and \
            shutil.which("adb") is not None

    @property
    def running(self):
        return self.proc is not None

    def pick_device(self):
        """Returns (serial, None) or (None, sentence saying what to do)."""
        devices = adb_devices()
        ready = [s for s, state in devices if state == "device"]
        if ready:
            # Prefer a cable: it is faster and does not need Wi-Fi.
            usb = [s for s in ready if ":" not in s and "._adb" not in s]
            return (usb or ready)[0], None
        if any(state == "unauthorized" for _s, state in devices):
            return None, ("Your phone is asking to allow USB debugging. On "
                          "the phone, choose Always allow from this "
                          "computer, then Allow. Then try again.")
        return None, ("No Android phone found. Connect it with a USB cable "
                      "with USB debugging on, or use Connect Android over "
                      "Wi-Fi. The help explains how.")

    def start(self):
        if self.proc is not None:
            return None
        if not self.available():
            return "The Android screen program scrcpy is not installed."
        serial, err = self.pick_device()
        if err:
            return err
        self.output = []
        self.stopping = False
        # --keyboard=uhid: the phone sees a real keyboard, so TalkBack
        # keyboard shortcuts work. --shortcut-mod=rsuper: keep Alt and the
        # Windows key free for the phone (scrcpy's own shortcuts would use
        # them otherwise).
        cmd = ["scrcpy", "-s", serial, "--keyboard=uhid",
               "--shortcut-mod=rsuper", "--window-title", ANDROID_WINDOW]
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            self.proc = None
            return f"The Android screen could not start: {e}"
        GLib.io_add_watch(self.proc.stdout.fileno(),
                          GLib.IO_IN | GLib.IO_HUP, self._on_output)
        return None

    def _on_output(self, fd, cond):
        chunk = b""
        if cond & GLib.IO_IN:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                chunk = b""
        if chunk:
            text = chunk.decode("utf-8", "replace")
            self.output.append(text)
            self.output = self.output[-50:]
            low = text.lower()
            if "texture:" in low or "renderer:" in low:
                self.on_status(
                    "The Android screen is on. Its window is called Android "
                    "phone. Keys you press in that window go to the phone.",
                    True)
            if "audio" in low and ("not supported" in low or
                                   "android 11" in low):
                self.on_status("The screen works, but sound from the phone "
                               "needs Android 11 or newer.", True)
            return True
        proc, self.proc = self.proc, None
        if proc is not None:
            code = proc.wait()
            log = "".join(self.output).lower()
            if self.stopping or code == 0:
                self.on_status("Android screen is off.", True)
            elif "unauthorized" in log:
                self.on_status("Allow USB debugging on your phone, then "
                               "try again.", True)
            else:
                self.on_status("The Android screen stopped. Check that the "
                               "phone is connected and unlocked, then try "
                               "again.", True)
        return False

    def stop(self):
        if self.proc is None:
            return
        self.stopping = True
        try:
            # Only the process group this program started itself.
            os.killpg(self.proc.pid, signal.SIGTERM)
        except OSError:
            pass
