---
id: nw-g5-error-codes
title: NW-G5 error codes
category: equipment
applies_to: [NW-G5]
status: current
last_reviewed: 2026-10-12
facts: [device.NW-G5]
---

# NW-G5 error codes

The NW-G5 gateway shows an error code in the Northwind app (Equipment > Gateway status) and on the admin page at `http://192.168.1.1`. When the light bar is solid red, there is always a code.

These codes are for the NW-G5 only. The NW-G5e uses some of the same numbers with different meanings, E-104 in particular. Check the model before you act on a code; see "NW-G5e error codes" for the older model.

## Quick reference

| Code | Meaning | First action |
|---|---|---|
| E-101 | No light signal from the fiber terminal | Check the NW-ONT2 lights |
| E-102 | Cable between the fiber terminal and the gateway is disconnected | Reseat the cable in the blue WAN port |
| E-103 | Gateway did not get an internet address | Restart the gateway |
| E-104 | Gateway not activated on the account | Check the serial number on the account |
| E-105 | Firmware update failed | Leave powered on; it retries on its own |
| E-107 | Gateway is overheating | Improve ventilation |
| E-110 | Wi-Fi radio fault | Restart, then replace if it returns |

## E-101: no light signal

The gateway is not receiving anything from the fiber terminal. Ask the customer to look at the NW-ONT2 (the small box where the fiber cable enters the home). If its LOS light is red, the fiber line itself has a problem and only a technician can fix it; check for an area outage first, then follow "Red LOS light on the fiber terminal". If the ONT lights look normal, treat it as E-102.

## E-102: WAN cable disconnected

The Ethernet cable from the ONT must go into the blue WAN port on the gateway, not into one of the yellow ports. Ask the customer to unplug both ends and push them back in until they click. If they have a spare Ethernet cable, try it. The code clears within a minute once the link is up.

## E-103: no internet address

Usually temporary after a power cut or maintenance. Restart the gateway (unplug for 30 seconds). If E-103 is still shown 15 minutes after the restart and there is no outage in the area, escalate to network support with the gateway serial number.

## E-104: gateway not activated

The network does not recognise this gateway for this account. This happens when a replacement gateway was installed but the serial number on the account was not updated, or when a customer plugs in a gateway from a previous address.

1. Ask the customer to read the serial number from the label on the bottom. An NW-G5 serial is `NWG5` followed by seven digits, for example `NWG50418273`. If it is `NWG5E` followed by six digits, the customer has an NW-G5e: stop and use "NW-G5e error codes" instead, because E-104 means something else on that model.
2. Compare it with the device listed on the account.
3. If they differ, the account needs the new serial. Agents cannot change it; escalate to provisioning with both serial numbers. Activation takes effect within 30 minutes of the change.
4. If they match, restart the gateway once. If E-104 remains, escalate to provisioning.

Do not ask the customer to factory reset for E-104; it does not help on this model.

## E-105: firmware update failed

The gateway keeps the previous firmware and retries overnight. Tell the customer not to unplug it. If E-105 is still shown after 48 hours, see "Gateway firmware updates".

## E-107: overheating

The gateway slows down and may restart itself when it is too hot. Ask where it is placed: inside a closed cabinet, on top of another device or in direct sun are the usual causes. It needs about 10 cm of free space on every side. The code clears once it has cooled down for 20 minutes. If it keeps coming back in a well-ventilated spot, the gateway needs replacement; book a technician visit.

## E-110: Wi-Fi radio fault

Wired connections still work but Wi-Fi is off. Restart the gateway. If E-110 returns after two restarts, try a factory reset (see "NW-G5 gateway restart and factory reset"). If it returns after the reset, the gateway needs replacement.
