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

## The "Bluetooth Pairing" desktop icon

The icon runs `sona-bt-pair-now`. It:

- turns Bluetooth on,
- starts the pairing helper if it is not running,
- makes the computer visible to other devices for 3 minutes,
- and says aloud that it is ready.

## Build and run

You need Nix.

    nix-build
    ./result/bin/sona-bt-pair        # the pairing helper; keep it running
    ./result/bin/sona-bt-pair-now    # get ready to pair for 3 minutes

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
