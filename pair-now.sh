#!/usr/bin/env bash
# Sona Bluetooth Pairing: get ready to pair a new device.
# Starts the accessible pairing helper if needed, turns Bluetooth on,
# and makes this computer visible to other devices for 3 minutes.
HELPER="@helper@"
# Only the background helper, not an open window (which has --window).
if ! pgrep -u "$(id -u)" -f 'sona-bt-pair(-wrapped|\.py)?$' >/dev/null; then
  setsid -f "$HELPER" >/dev/null 2>&1
  sleep 2
fi
rfkill unblock bluetooth 2>/dev/null
sleep 1
if bluetoothctl power on >/dev/null 2>&1 \
   && bluetoothctl discoverable-timeout 180 >/dev/null 2>&1 \
   && bluetoothctl pairable on >/dev/null 2>&1 \
   && bluetoothctl discoverable on >/dev/null 2>&1; then
  name=$(bluetoothctl show | sed -n 's/^\s*Alias: //p' | head -1)
  spd-say -P important "Bluetooth is on. This computer is ready to pair for 3 minutes. On your phone or device, choose ${name:-this computer}. When you hear the code, press Enter if it matches."
else
  spd-say -P important "Sorry, Bluetooth could not be turned on. The Bluetooth adapter may be switched off or missing."
fi
