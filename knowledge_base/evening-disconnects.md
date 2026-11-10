---
id: evening-disconnects
title: Disconnects at the same time every evening
category: troubleshooting
applies_to: [NW-G5, NW-G5e]
status: current
last_reviewed: 2026-10-20
facts: [credit.approval_threshold]
---

# Disconnects at the same time every evening

Use this guide when a customer says the internet "cuts out", "drops" or "goes off" repeatedly in the evening, typically between 19:00 and 23:00, and works normally during the day. If the connection stays up but gets slow in the evening, that is a different problem; see "Evening slowdowns and congestion".

## Confirm what the customer means

Customers use "the internet drops" for several different things. Ask:

- Does every device lose the internet at the same moment, or only one device?
- Is it only Wi-Fi, or do wired devices (a TV or console on a cable) drop as well?
- How long is it gone: seconds, a few minutes, or until they restart something?
- Since when, and roughly how many times per evening?

Only one device dropping points to that device; see "One device cannot connect". Only Wi-Fi dropping, with wired devices fine, points to Wi-Fi interference (below).

## Check the connection history

The account's connection history shows every time the gateway lost and regained its connection to our network, with timestamps in the customer's local time.

- **Disconnect events in the history at the times the customer describes:** the whole connection is going down. Continue with "Causes of whole-connection drops".
- **No events, but the customer reports drops:** the gateway stayed connected to us. The problem is inside the home, almost always Wi-Fi. Continue with "Wi-Fi drops in the evening".

A pattern of two or more disconnects every evening for several days, each lasting a few minutes, is a recognised pattern. Note the number of evenings and the typical times; you will need them for escalation.

## Causes of whole-connection drops

Work through these in order:

1. **Power.** Ask whether the gateway or the fiber terminal is plugged into a power strip with a switch, a timer or a smart plug. Evening timers for lamps or entertainment units are a common cause. The equipment must be on a wall socket or an always-on strip.
2. **Heat.** In the evening many devices are in use and the gateway works hardest. On an NW-G5, check for error E-107 (overheating) in the app. Make sure the gateway is not in a closed cabinet.
3. **Cabling.** Ask the customer to check that the cable between the fiber terminal and the gateway clicks into place at both ends. A loose cable can drop when the unit warms up.
4. **Restart in the right order.** For an NW-G5e, restart the fiber terminal first and then the gateway; see "NW-G5e reset procedure". For an NW-G5, a normal restart is enough.

Then ask the customer to note the next evening's drops and check the history again the following day.

## Wi-Fi drops in the evening

When the history shows no disconnects, neighbours' Wi-Fi networks are the most likely cause: evenings are when everyone streams. Suggest:

- moving the gateway out of corners and away from TVs and microwaves
- using the 5 GHz network for nearby devices; see "2.4 GHz and 5 GHz Wi-Fi"
- an NW-M2 extender for distant rooms (NW-G5 only)

## When to escalate

Escalate to network support, with the connection history attached, when:

- disconnect events appear on three or more evenings after the power, heat and cabling checks, or
- the history shows drops at exactly the same minute every evening, which suggests a fault on our side rather than in the home.

Network support may book a technician to measure the fiber signal. Offer the first available appointment; see "Booking a technician appointment".

## Credits

Repeated disconnects confirmed in the history, where the cause is not in the customer's home, qualify as a service issue under the "Service credit policy". Once the customer has done the power, heat and cabling checks above and the history still shows the drops, treat the cause as outside the home: a credit can be proposed while the case is escalated to network support. Escalating does not replace the credit, and the credit does not replace escalating. Credits of $10 or less can be issued directly; anything larger needs operator approval. Do not offer a credit for Wi-Fi-only drops caused by the home setup.
