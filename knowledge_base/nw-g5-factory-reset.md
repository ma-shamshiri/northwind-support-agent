---
id: nw-g5-factory-reset
title: NW-G5 gateway restart and factory reset
category: equipment
applies_to: [NW-G5]
status: current
last_reviewed: 2026-10-12
facts: [device.NW-G5]
---

# NW-G5 gateway restart and factory reset

This page covers the white NW-G5 gateway with a single light bar on the front. The older black NW-G5e has a different reset procedure; see "NW-G5e reset procedure". If you are not sure which model the customer has, check the device on the account or ask them to read the label on the bottom: NW-G5 serial numbers start with `NWG5` followed by seven digits.

A restart fixes most temporary problems and keeps all settings. A factory reset erases the customer's Wi-Fi name, password, extender pairing and port forwarding. Always try a restart first.

## Restart the gateway

1. Ask the customer to unplug the gateway's power cable from the wall or the back of the gateway. Do not use the reset hole.
2. Wait 30 seconds.
3. Plug the power cable back in.
4. The light bar pulses white while the gateway starts. It turns solid white when the connection is up, usually within 3 minutes.

If the light bar turns solid red or flashes amber for more than 5 minutes after the restart, note the error code shown in the Northwind app (Equipment > Gateway status) and check "NW-G5 error codes".

## Before a factory reset

Only factory reset when a restart has not helped and one of these applies:

- the customer has forgotten the Wi-Fi password and cannot sign in to the app
- the gateway shows error E-110 after two restarts
- a senior agent or technician asked for it

Tell the customer what they will lose: their custom Wi-Fi name and password, any NW-M2 extenders paired to the gateway, port forwarding rules and parental controls. Devices in the home will need to reconnect.

## Factory reset steps

1. Leave the gateway powered on and connected to the fiber terminal (NW-ONT2).
2. Find the small reset button on the back, next to the power socket.
3. Press and hold it for 10 seconds with a paperclip, until the light bar flashes amber.
4. Release the button. The gateway restarts on its own. Do not unplug it during this time.
5. After about 5 minutes the light bar turns solid white. The gateway now uses the Wi-Fi name and password printed on the label on the bottom.

The NW-G5 does not need any login details to reconnect to our network; it is activated by its serial number. If it does not come back online, see error E-104 in "NW-G5 error codes".

## After the reset

The reset is only half of the job. Continue with "NW-G5 setup after a factory reset" to restore the Wi-Fi name, pair extenders again and check that the customer's devices reconnect.
