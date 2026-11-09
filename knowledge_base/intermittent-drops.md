---
id: intermittent-drops
title: Intermittent connection drops
category: troubleshooting
applies_to: [NW-G5, NW-G5e, NW-ONT2]
status: current
last_reviewed: 2026-10-08
facts: [device.NW-G5]
---

# Intermittent connection drops

Use this page when the connection drops at random: in the morning, during the day, at night, with no fixed pattern. The customer may say video calls freeze, downloads stop and restart, or "the internet keeps going off for a minute". If the drops happen at roughly the same time every evening, use "Disconnects at the same time every evening" instead; it has its own causes and escalation route. If nothing works at all right now, use "No internet connection at all".

## Questions to ask first

- When did it start, and did anything change around then: a new device, moved furniture, a power cut, a new power strip?
- How often does it happen: several times an hour, a few times a day, a few times a week?
- Does it affect every device at once, or only one device or one room?
- Are wired devices affected too, or only Wi-Fi?
- What does the gateway light do during a drop, if the customer has seen it?

Write down the answers. Random drops are hard to diagnose from one conversation, and the next agent needs this history.

## Check the connection history

The connection history on the account records every time the gateway lost its connection to our network.

- **Events at random times matching the customer's description:** the whole connection drops. Go to "Whole-connection drops".
- **No events, but the customer still reports drops:** the gateway stayed online. The problem is inside the home, usually Wi-Fi or a single device. Go to "Drops inside the home".
- **Short events between 02:00 and 04:00 only:** these are NW-G5 firmware updates and are expected; see "Gateway firmware updates".

## Whole-connection drops

Work through these and stop when one explains the pattern:

1. **Fiber terminal lights.** Ask the customer to watch the NW-ONT2 during a drop if they can. LOS turning red, even briefly, points to a fiber fault; see "Red LOS light on the fiber terminal". PON flashing during a drop points to a registration problem; see "NW-ONT2 fiber terminal lights".
2. **Fiber cable.** Ask whether the thin fiber cable near the terminal is tightly bent, pinched behind furniture or pulled. A stressed fiber cable can cause drops that come and go. Do not ask the customer to unplug it.
3. **Ethernet cable.** Reseat the cable between the terminal and the gateway at both ends. A worn cable that is moved or stepped on causes random drops. Try a spare cable if available.
4. **Power.** Check that both boxes are on a wall socket or an always-on strip, and that the adapters are firmly plugged in.
5. **Gateway errors.** On an NW-G5, check the app for E-107 (overheating) or E-103. On an NW-G5e, check the admin page for E-106 (memory full), which causes drops after weeks of running; restart in the right order, fiber terminal first.

## Drops inside the home

- **Only one device:** see "One device cannot connect". Power-saving settings on laptops and phones often cause Wi-Fi to drop on that device alone.
- **Only Wi-Fi, in some rooms:** usually range. See "Wi-Fi range and dead zones".
- **Only Wi-Fi, everywhere:** check for E-110 on an NW-G5 or E-108 on an NW-G5e. Interference from a new device near the gateway, such as a baby monitor or a wireless speaker base, is also common.
- **Only one wired device:** try a different cable and a different yellow port.

## When to escalate

Escalate to network support when, after the checks above:

- the connection history shows five or more disconnect events in any 48 hours, or
- LOS or PON was seen changing during a drop, or
- the drops continue after a gateway replacement.

Include the connection history, the questions you asked and the steps already tried. Network support may book a technician to test the fiber line; offer the first available slot. Disconnects confirmed in the history and caused on our side can qualify for a credit as a service issue under the "Service credit policy".
