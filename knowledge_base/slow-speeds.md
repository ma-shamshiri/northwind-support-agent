---
id: slow-speeds
title: Slow internet speeds
category: troubleshooting
applies_to: [NW-G5, NW-G5e, fiber-300, fiber-1000, fiber-2000]
status: current
last_reviewed: 2026-10-02
facts: [plan.fiber-300.name, plan.fiber-300.speed, plan.fiber-1000.name, plan.fiber-1000.speed, plan.fiber-2000.name, plan.fiber-2000.speed]
---

# Slow internet speeds

Use this page when a customer says the internet is slow in general, at any time of day. If the slowness is only in the evening, see "Evening slowdowns and congestion". If the connection keeps dropping rather than being slow, see "Intermittent connection drops".

"Slow" means different things to different customers. Before changing anything, find out what they expect, what they measured and how.

## What to ask

- Which plan are they on, and what speed do they expect?
- What feels slow: everything, one website or service, one device, one room?
- Have they run a speed test? On which device, wired or Wi-Fi, and in which room?
- Which gateway do they have? The NW-G5e limits Wi-Fi speed considerably.

## Plan speeds and what to expect

All plans are symmetric: the upload speed is the same as the download speed.

- Fiber 300: 300 Mbps
- Fiber 1 Gig: 1,000 Mbps
- Fiber 2 Gig: 2,000 Mbps

A device wired to the gateway with a Cat 6 cable should measure at least 90% of the plan speed. Wi-Fi is slower and varies with distance and walls: in the same room as an NW-G5, modern devices typically reach 600-900 Mbps; on an NW-G5e, about 400 Mbps at best. So a Fiber 1 Gig customer seeing 500 Mbps on a phone two rooms away has a normal result, not a fault. For a fuller explanation to give customers, see "Advertised and real-world speeds".

## Common causes

Work through these in order of likelihood:

1. **Wi-Fi distance and walls.** The most common cause. Test next to the gateway; if it is fast there, the problem is coverage. See "Wi-Fi range and dead zones".
2. **The device itself.** Older phones, laptops and smart TVs often cannot go above 100-300 Mbps on Wi-Fi, and many TVs have a 100 Mbps Ethernet port. Compare with a second, newer device.
3. **Port and cable limits.** A 1 Gbps port or a Cat 5 cable caps the result at about 940 Mbps. On Fiber 2 Gig, full speed needs a device with a 2.5 Gbps or faster port on the NW-G5's 2.5 Gbps LAN port, or several devices running at once.
4. **Other activity.** Backups, game downloads, cloud photo syncing and other people streaming all share the connection.
5. **VPNs and security software.** A VPN routes traffic through a distant server and often halves speeds. Ask the customer to test with it switched off.
6. **The gateway.** On an NW-G5, check the app for E-107 (overheating). An NW-G5e that has run for many weeks slows down; restart it in the right order (see "NW-G5e reset procedure").

## One slow website or service

If speed tests are fine but one streaming service or website is slow, the problem is usually on that service's side or the route to it. Ask the customer to try another service. We cannot speed up a third-party site, but if several popular services are slow at once while speed tests are normal, note the services and times and escalate to network support.

## When to escalate

Escalate to network support only with a wired result: a speed test on a Cat 6 cable, other devices paused, below 50% of the plan speed, repeated at least twice on different days. Include the results with date and time, the device used and the gateway model. Wi-Fi-only results are not enough for escalation.

If the customer's needs simply exceed their plan, for example several 4K streams and large uploads at once, explain the options in "Changing plans". Do not suggest an upgrade when the measured problem is Wi-Fi; a faster plan will not help.
