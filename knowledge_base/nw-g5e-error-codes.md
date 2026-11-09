---
id: nw-g5e-error-codes
title: NW-G5e error codes
category: equipment
applies_to: [NW-G5e]
status: current
last_reviewed: 2026-10-12
---

# NW-G5e error codes

The NW-G5e shows error codes on its admin page (`http://192.168.0.1`, Status) and its Internet light turns orange. It does not report to the Northwind app, so ask the customer to read the code from the admin page.

Several numbers overlap with the NW-G5 but mean different things. Confirm the model first: black case and four lights means NW-G5e. The serial number on the label settles it: an NW-G5e serial is `NWG5E` followed by six digits, while an NW-G5 serial is `NWG5` followed by seven digits. Both start with the same four characters, so read the fifth: a letter E means NW-G5e. For the white NW-G5, see "NW-G5 error codes".

## Quick reference

| Code | Meaning on the NW-G5e | First action |
|---|---|---|
| E-101 | No light signal from the fiber terminal | Check the NW-ONT2 lights |
| E-104 | Connection login (PPPoE) rejected | Re-enter the PPPoE username and password |
| E-106 | Gateway memory full | Restart in the right order |
| E-108 | Wi-Fi switched off with the button | Press the Wi-Fi button on the side |
| E-109 | Firmware too old for the network | Book an equipment swap |

## E-101: no light signal

Same meaning as on the NW-G5. Look at the fiber terminal: a red LOS light means a fault on the fiber line; check for an area outage, then follow "Red LOS light on the fiber terminal".

## E-104: login rejected

On the NW-G5e, E-104 means the network refused the PPPoE username or password. It almost always follows a factory reset or a mistyped password. It is not an activation problem, and the NW-G5 E-104 steps do not apply.

1. Read the PPPoE username and password from the account (Connection details).
2. Ask the customer to open `http://192.168.0.1`, go to Internet > Connection and type both again. Both are case sensitive; the username ends in `@nwfiber`.
3. Save and wait one minute.
4. If E-104 remains with a correctly typed login, the login may have been reset on our side. Escalate to provisioning; do not generate a new one yourself.

## E-106: memory full

The NW-G5e slows down and drops connections when it has been running for many weeks. Restart it in the right order: fiber terminal first, then gateway (see "NW-G5e reset procedure"). If E-106 returns within a week, offer the free swap to an NW-G5.

## E-108: Wi-Fi switched off

The NW-G5e has a Wi-Fi button on its right side that turns Wi-Fi off completely. Customers press it by accident when moving the gateway. Press it once; the Wi-Fi light turns green within 30 seconds.

## E-109: firmware too old

The NW-G5e cannot install current firmware and some network upgrades reject it. There is no fix on the device. Book a technician visit to swap it for an NW-G5 at no charge.
