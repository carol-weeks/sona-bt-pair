# Sona Bluetooth Pairing

Pair phones, headphones, speakers and keyboards with a Linux computer,
using a screen reader.

Many Linux Bluetooth tools ask you to confirm a pairing in a pop-up
notification. Screen readers often cannot reach the buttons in those
notifications, so pairing fails. Sona Bluetooth Pairing fixes that.

## What it does

- When a device asks to pair, it says the device name and the code aloud.
- It opens a normal window with two buttons: "Yes, pair" and "No, refuse".
  The window gets keyboard focus, so your screen reader reads it.
- Press Enter for yes. Press Escape for no.
- Nothing is paired unless you choose yes.
- After you choose yes, the device is marked as trusted, so it reconnects
  by itself later.
- For headphones that need a code, it offers 0000. Press Enter to use it.

## The window

The "Bluetooth Pairing" desktop icon opens the window
(`sona-bt-pair --window`). It has two sections.

### Pair a new device

The "Get ready to pair" button runs `sona-bt-pair-now`. It:

- turns Bluetooth on,
- starts the pairing helper if it is not running,
- makes the computer visible to other devices for 3 minutes,
- and says aloud that it is ready.

### Your phone on this computer

See your phone screen here, hear your phone through this computer, and
control the phone with this computer's keyboard. Works with iPhone and
Android. Choose "My phone is an iPhone" or "My phone is an Android phone"
first; the app remembers your choice.

#### Android phones

- **Start phone screen, sound and control.** Uses scrcpy. The phone screen
  shows in a window called "Android phone", the phone sound (including
  TalkBack) plays here on Android 11 and newer, and everything you type in
  that window goes to the phone as a real keyboard, so TalkBack's own keys
  work (the TalkBack key is Alt). Alt+Tab comes back to the app.
- It needs USB debugging on the phone (Settings, About phone, activate
  Build number 7 times, then System, Developer options, USB debugging).
  Connect with a USB cable, or choose **Connect Android over Wi-Fi** and
  type the pairing address, pairing code and connect address from the
  phone's Wireless debugging screen (Android 11 and newer).
- The phone keyboard over Bluetooth works for Android too: on the phone,
  Settings, Connected devices, Pair new device, Sona Keyboard. The F keys
  then send TalkBack commands.

#### iPhone

- **Start phone keyboard.** This computer becomes a Bluetooth keyboard
  called "Sona Keyboard". On the phone, open Settings, then Bluetooth,
  and choose Sona Keyboard. Then go to the "Phone keyboard" button and
  type. Every key goes to the phone. With VoiceOver (iPhone) or TalkBack
  (Android) you can do almost everything this way. No system change is
  needed for this part.
- **Start phone screen and sound.** This computer becomes an AirPlay
  receiver called "Sona Computer", using UxPlay. On an iPhone, open
  Control Center, choose Screen Mirroring, then Sona Computer. The phone
  screen shows in a window, and the phone sound, including VoiceOver,
  plays here. The phone and the computer must be on the same Wi-Fi.

Keys in the phone keyboard area (the same F key does the same job on
both phones; they send VoiceOver or TalkBack commands):

- Alt is the phone's Option key. The Windows key is its Command key.
- VoiceOver keys are Control plus Alt. The TalkBack key is Alt.
  Escape goes back.
- F1: hear the list of keys.
- F2: previous item. F3: next item. F4: activate, like a double tap.
- F5: Home screen. F6: app switcher (iPhone) or recent apps (Android).
- F7: read from the top. F8: read from here.
- F9: volume down. F10: volume up. F11: play or pause.
- F12: leave the phone keyboard area.

The F keys are there because the desktop uses some real VoiceOver key
combinations (Control+Alt+arrows switch workspaces).

The screen reader cannot read the phone screen picture; it is a video.
VoiceOver speaks through the computer instead.

#### System settings for the phone screen (NixOS)

Phones find the AirPlay receiver with Avahi, and its network ports must
be open:

    services.avahi.enable = true;
    services.avahi.publish.enable = true;
    services.avahi.publish.userServices = true;
    networking.firewall.allowedTCPPorts = [ 7000 7001 7100 ];
    networking.firewall.allowedUDPPorts = [ 5353 6000 6001 7011 ];

## Build and run

You need Nix.

    nix-build
    ./result/bin/sona-bt-pair        # the pairing helper; keep it running
    ./result/bin/sona-bt-pair-now    # get ready to pair for 3 minutes
    ./result/bin/sona-bt-pair --window   # the window with both sections

To start the helper at login, add a file like this to
`~/.config/autostart/sona-bt-pair.desktop`:

    [Desktop Entry]
    Type=Application
    Name=Sona Bluetooth Pairing
    Exec=/path/to/result/bin/sona-bt-pair
    NoDisplay=true

If you use Blueman, turn off its own pairing notifications so the two do
not compete:

    dconf write /org/blueman/general/plugin-list "['!AuthAgent']"

To test the window without Bluetooth:

    ./result/bin/sona-bt-pair --test-dialog

## License

Sona Bluetooth Pairing is free software under the GNU Affero General
Public License, version 3 (AGPL-3.0). See the LICENSE file.
