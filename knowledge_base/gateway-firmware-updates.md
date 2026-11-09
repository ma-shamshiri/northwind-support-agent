---
id: gateway-firmware-updates
title: Gateway firmware updates
category: equipment
applies_to: [NW-G5, NW-G5e, NW-M2]
status: current
last_reviewed: 2026-10-14
facts: [device.NW-G5]
---

# Gateway firmware updates

Firmware is the software that runs inside the gateway. Updates fix faults, close security holes and keep the gateway compatible with changes on our network. How updates work depends on the model: the NW-G5 updates itself, the NW-G5e no longer receives updates at all.

## NW-G5: automatic overnight updates

- Updates are installed automatically between 02:00 and 04:00 local time. The customer does not need to do anything and cannot start an update from the app.
- During an update the light bar flashes amber and the internet is unavailable for a few minutes. The gateway restarts on its own, pulses white, then returns to solid white.
- Paired NW-M2 extenders update in the same window, straight after the gateway.
- Settings are kept: Wi-Fi name and password, extender pairing, port forwarding and bridge mode survive an update.

If a gateway is powered off during the whole window, it tries again the next night. Customers who switch the gateway off at night will fall behind on updates; recommend leaving it on.

Updates cannot be postponed or turned off. Customers who work at night and notice a short drop between 02:00 and 04:00 can be told that this is expected, happens only when an update is released, and lasts a few minutes.

## Flashing amber outside the update window

Flashing amber also means a factory reset is in progress. If the customer did not reset the gateway and the light flashes amber outside 02:00-04:00 for more than 10 minutes:

1. Check the Equipment section in the app for an error code.
2. Ask the customer not to unplug it yet; an interrupted update is the most likely cause of a failed one.
3. If it is still flashing after 30 minutes, restart the gateway once by unplugging it for 30 seconds.

## E-105: firmware update failed

E-105 means an update did not install. The gateway keeps running on its previous firmware, so the internet usually still works, and it retries the update automatically the next night.

1. Confirm whether the internet works. If it does, nothing urgent is needed.
2. Ask the customer to leave the gateway powered on and connected overnight.
3. Check again the next day. Most E-105 codes clear after the next night's attempt.
4. If E-105 is still shown after 48 hours, escalate to network support with the gateway serial number. They can push the update again from our side.
5. If E-105 returns after network support has pushed the update, the gateway needs replacement; book a technician visit.

Do not factory reset for E-105. A reset does not change the installed firmware and erases the customer's settings for nothing.

## NW-G5e: no further updates

The NW-G5e has reached the end of its software support. It keeps working with its current firmware but receives no fixes or security updates.

- There is no update to install and nothing the customer can trigger.
- Some network upgrades will not work with its old firmware. When that happens it shows E-109; see "NW-G5e error codes".
- When a customer asks about updates, security or new features on an NW-G5e, explain that the model is no longer updated and offer the free swap to an NW-G5, booked as a technician visit.

## What to tell customers who ask

- "Your gateway updates itself overnight between 2 and 4 in the morning. You may notice a short break while it restarts, and your settings are kept."
- For the NW-G5e: "This model no longer gets updates. We can swap it for our current gateway at no charge."
