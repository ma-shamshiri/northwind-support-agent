---
id: gaming-latency
title: Gaming lag and high ping
category: troubleshooting
applies_to: [NW-G5, NW-G5e]
status: current
last_reviewed: 2026-09-03
facts: [device.NW-G5]
---

# Gaming lag and high ping

Gamers usually complain about lag, rubber-banding or a high ping number rather than slow downloads. Ping (latency) is the time a message takes to reach the game server and come back, measured in milliseconds (ms). Download speed has very little to do with it: a Fiber 300 connection can have the same ping as Fiber 2 Gig. This page covers what affects latency and what the customer can change.

## Questions to ask

- Which game, and on which device (console, PC, handheld)?
- What ping does the game show, and what is normal for them?
- Is the device on Wi-Fi or a cable?
- Is it all the time, or at particular times, such as evenings or when others in the home are streaming?
- Which server region is the game connecting to?
- Does the game report packet loss, or a strict or moderate NAT type?

## Wired connection first

Wi-Fi adds delay and, more importantly, jitter (uneven delay), which games feel as stutter. The single most effective fix is an Ethernet cable from the console or PC to a yellow LAN port on the gateway. On the NW-G5, use the 2.5 Gbps port if the device supports it; any LAN port is fine for gaming.

If a cable is impossible, keep the device on 5 GHz and in the same room or one room from the gateway. On the NW-G5, an NW-M2 extender with a wired backhaul is better than a long Wi-Fi hop. See "2.4 GHz and 5 GHz Wi-Fi".

## Other traffic in the home

Large downloads, cloud backups, game updates on another console and 4K streaming on several TVs can raise ping for everyone. Ask the customer to test once with nothing else running. If ping drops, the cause is load inside the home, not our network. Scheduling big downloads overnight helps.

## Server distance

Our service areas are in the US Central time zone. Ping to game servers in the central US is normally low; servers on the coasts add more, and servers in Europe or Asia add a lot more, whatever the connection. Ask the customer to check that the game picked the nearest region. A high ping to a far-away region is expected and is not a fault.

## Port forwarding and NAT type

A "strict" or "moderate" NAT type can cause matchmaking and voice chat problems, but it does not raise ping.

- **NW-G5:** UPnP is on by default and most consoles open the ports they need on their own. If the game still reports strict NAT, set up port forwarding in the app under Equipment > Gateway > Advanced > Port forwarding, using the ports listed by the game publisher. Reserve an address for the console first so the rule keeps working.
- **NW-G5e:** set up port forwarding on the admin page at `http://192.168.0.1`.
- If the customer uses their own router behind our gateway, port forwarding must be done on their router; see "Using your own router".

Port forwarding rules are erased by a factory reset; see "NW-G5 setup after a factory reset".

## Measure it

Ask for a speed test on a wired device (see "Running a speed test correctly"); the result shows ping as well as speed. A wired ping that is consistently high to nearby test servers, or packet loss on a cable, is worth investigating on our side. Collect the results with dates and times.

## When to escalate

Escalate to network support when, on a wired device with nothing else running:

- packet loss appears in several tests on different days, or
- ping to a nearby test server is consistently much higher than the customer's usual value.

Include the test results, the game and server region, and the times. Do not escalate high ping to distant servers or problems that only occur over Wi-Fi.
