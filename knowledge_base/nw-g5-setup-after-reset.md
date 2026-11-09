---
id: nw-g5-setup-after-reset
title: NW-G5 setup after a factory reset
category: equipment
applies_to: [NW-G5, NW-M2]
status: current
last_reviewed: 2026-10-12
facts: [device.NW-G5]
---

# NW-G5 setup after a factory reset

Second part of the factory reset procedure for the NW-G5 gateway. Start with "NW-G5 gateway restart and factory reset" if the reset has not been done yet. This page does not apply to the NW-G5e.

## Check the gateway is online

The light bar must be solid white before you continue. Ask the customer to connect a phone or laptop to the Wi-Fi name printed on the label on the bottom of the gateway, using the password on the same label. If websites load, the gateway is online.

## Restore the Wi-Fi name and password

Customers usually want their old Wi-Fi name back, because then their devices reconnect on their own.

1. In the Northwind app, go to Equipment > Gateway > Wi-Fi settings. The app finds the gateway automatically once the phone is on its Wi-Fi.
2. Alternatively, open `http://192.168.1.1` in a browser and sign in with the admin password from the label.
3. Enter the previous Wi-Fi name and password exactly, including capital letters.
4. Save. The gateway restarts its Wi-Fi for about a minute.

If the customer does not remember the old name and password, set new ones and explain that each device will need to join the new network once.

## Pair NW-M2 extenders again

A factory reset removes extender pairing.

1. Plug the NW-M2 extender in within a few metres of the gateway.
2. Press the WPS button on the front of the gateway, then within 2 minutes press the pair button on the extender.
3. The extender light turns solid white when paired. Then move it back to its usual place.

Repeat for each extender. For placement advice, see "NW-M2 mesh extender setup".

## Restore other settings

Port forwarding, reserved addresses and parental controls are not restored automatically. Ask the customer whether they had any. Gaming consoles and home servers are the usual cases. They can set them up again in the app under Equipment > Gateway > Advanced.

## Confirm and close

Ask the customer to check the devices that matter most to them: TV, work laptop, smart home hub. If a single device will not join, see "One device cannot connect".
