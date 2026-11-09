---
id: smart-home-devices
title: Smart home devices will not connect
category: troubleshooting
applies_to: [NW-G5, NW-G5e]
status: current
last_reviewed: 2026-09-18
facts: [device.NW-G5]
---

# Smart home devices will not connect

Smart plugs, bulbs, cameras, doorbells, thermostats and robot vacuums often fail during setup on a modern gateway. Most of them only support 2.4 GHz Wi-Fi, and their setup apps expect to see a separate 2.4 GHz network. This page explains the fix for each gateway model and the other common causes.

## Questions to ask

- What kind of device and which brand app is used for setup?
- At which step does it fail: the device is not found, it rejects the Wi-Fi password, or it joins and then goes offline?
- Is the phone running the setup app on the same Wi-Fi network?
- Which gateway: the white NW-G5 or the black NW-G5e?

## Why setup fails on the NW-G5

The NW-G5 puts 2.4 GHz and 5 GHz under one Wi-Fi name. During setup, many devices need the phone and the device on the same band. The phone is usually on 5 GHz, the device can only use 2.4 GHz, and the setup app gives up. Some apps also refuse any network that "might be 5 GHz".

The NW-G5 supports these devices once they are set up; only the setup step needs help.

## Use the temporary 2.4 GHz network (NW-G5)

1. In the Northwind app, open Equipment > Gateway > Wi-Fi settings > Smart device setup and turn on the temporary 2.4 GHz network.
2. A network with the normal Wi-Fi name followed by `-setup` appears, with the same password.
3. Connect the phone to the `-setup` network. Accept any warning that it has no internet for a moment.
4. Open the device's own app and run its setup, choosing the `-setup` network when asked.
5. When the device is online, switch the phone back to the normal Wi-Fi name.
6. Turn the temporary network off, or leave it; it switches itself off after 24 hours.

Most devices move to the main network on their own afterwards because it carries 2.4 GHz under the same password. If a device goes offline when the temporary network switches off, repeat setup and, in the device app, choose the main Wi-Fi name instead of `-setup` at step 4 while the phone stays on `-setup`.

## Setup on the NW-G5e

The NW-G5e already broadcasts separate networks: the label name for 2.4 GHz and the same name ending in `-5G` for 5 GHz. Ask the customer to:

1. Connect the phone to the network without `-5G`.
2. Run the device setup and choose the same network.
3. Switch the phone back to `-5G` afterwards if they prefer.

See "2.4 GHz and 5 GHz Wi-Fi" for more on the bands.

## Other common causes

- **Password characters.** Some cheap devices fail with long passwords or special characters. If everything else is right, a simpler Wi-Fi password may be the only fix; see "Wi-Fi name and password".
- **Distance.** Smart devices have weak radios. Run setup within a few metres of the gateway or an NW-M2 extender, then move the device.
- **Old setup attempts.** Reset the smart device itself as the manufacturer describes, then start again.
- **Device limits on the smart hub.** Some hubs and brand apps cap the number of devices; that limit is not ours.
- **Blocked devices.** Check the device is not paused or blocked in Equipment > Gateway > Connected devices on the NW-G5.

## After a gateway change

After a factory reset or a gateway swap, smart devices look for the old Wi-Fi name and password. Restoring the exact previous name and password reconnects most of them without new setup; see "NW-G5 setup after a factory reset".

## Escalate or not

These are setup problems in the home, not network faults. Escalate only if the temporary network does not appear on an NW-G5 after a gateway restart; include the gateway serial number.
