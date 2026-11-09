---
id: one-device-cannot-connect
title: One device cannot connect
category: troubleshooting
applies_to: [NW-G5, NW-G5e]
status: current
last_reviewed: 2026-08-27
facts: [device.NW-G5]
---

# One device cannot connect

Use this page when the internet works on other devices in the home but one phone, laptop, TV or console will not connect or connects without internet. Because other devices work, the line and the gateway are online; the problem is between that one device and the Wi-Fi. If nothing in the home works, see "No internet connection at all" instead.

## Questions to ask first

- Which device is it, and roughly how old?
- Does it see the Wi-Fi name at all? Does it reject the password, or connect but show "no internet"?
- Did it work before? What changed: a new gateway, a factory reset, a new password, a software update on the device?
- Which gateway does the customer have? White with one light bar is the NW-G5; black with four lights is the NW-G5e.

## Device does not see the network

1. Check the device is in range: try it in the same room as the gateway.
2. Older devices (roughly ten years or more) may only support 2.4 GHz. On the NW-G5 this is handled automatically under the combined name, but some very old devices still fail; try the temporary 2.4 GHz network described in "2.4 GHz and 5 GHz Wi-Fi". On the NW-G5e, ask the customer to join the network without `-5G`.
3. If the Wi-Fi name was changed recently, the device is looking for the old name. Join the new one manually.

## Password rejected

1. Ask the customer to retype the password slowly; it is case sensitive. Show-password options on phones help.
2. Make sure they are using the current password, not the one printed on the label, unless the gateway was factory reset. See "Wi-Fi name and password".
3. If the device has joined this network before, forget it first (next section) and join again.

## Forget the network and rejoin

A stored, outdated network profile is the most common cause after a password change or a gateway swap.

1. On the device, open the Wi-Fi settings and choose the Northwind network.
2. Select Forget (phones and laptops) or delete the saved network (TVs and consoles).
3. Restart the device.
4. Join the network again and type the password.

## Connected but no internet

- Restart the device. If it is a laptop, also turn Wi-Fi off and on.
- Check for a VPN, proxy or security app on the device and pause it to test.
- Check whether the device has a manually set IP address or DNS server from a previous network; set both back to automatic. For DNS issues see "Websites not loading".
- Try a cable if the device has an Ethernet port. If it works wired, the problem is the device's Wi-Fi.

## Blocked devices and MAC filtering

On the NW-G5, a device can be blocked in the app under Equipment > Gateway > Connected devices, or by parental controls with a schedule. Ask the customer to check whether the device shows as Blocked or Paused and unblock it. Some customers or family members set this up and forget about it.

The NW-G5e has MAC filtering on its admin page (`http://192.168.0.1`, Wireless > Access control). If filtering is on, only listed devices can join; add the device or switch filtering off.

Private or random hardware addresses on newer phones can make a paused device look like a new one; this is expected.

## When it is the device

If the device fails in the same room as the gateway, after forgetting the network and with no blocks, while every other device works, the fault is almost certainly the device itself. Suggest the customer check the manufacturer's support or update the device's software. Do not replace the gateway for a single-device problem unless the NW-G5 shows error E-110 (see "NW-G5 error codes").
