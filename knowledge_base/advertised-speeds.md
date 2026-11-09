---
id: advertised-speeds
title: Advertised and real-world speeds
category: plans
applies_to: [fiber-300, fiber-1000, fiber-2000, NW-G5, NW-G5e]
status: current
last_reviewed: 2026-08-27
facts: [plan.fiber-300.name, plan.fiber-300.speed, plan.fiber-300.price, plan.fiber-1000.name, plan.fiber-1000.speed, plan.fiber-1000.price, plan.fiber-2000.name, plan.fiber-2000.speed, plan.fiber-2000.price, device.NW-G5]
---

# Advertised and real-world speeds

The speed in a plan's name is what we deliver to the gateway, in both directions. A single phone or laptop will often measure less, and that is usually not a fault. This page explains what customers should expect, so you can tell a normal result from one worth investigating.

## What to expect by connection type

| Plan | Monthly price | Plan speed | Wired, Cat 6 cable | NW-G5 Wi-Fi, same room |
|---|---|---|---|---|
| Fiber 300 | $45 | 300 Mbps | 270 Mbps or more | close to the plan speed |
| Fiber 1 Gig | $65 | 1,000 Mbps | 900 Mbps or more | typically 600-900 Mbps |
| Fiber 2 Gig | $90 | 2,000 Mbps | 1,800 Mbps or more, with a 2.5 Gbps port | typically 600-900 Mbps per device |

The wired figure is the benchmark: a wired test with a Cat 6 cable should reach at least 90% of the plan speed. Wi-Fi figures vary with walls, distance and the device itself.

## Why Wi-Fi is slower than wired

- Wi-Fi speed drops with every wall and floor between the device and the gateway.
- The device's Wi-Fi chip sets a ceiling. Many phones and older laptops top out well below 600 Mbps even next to the gateway.
- Every device on the same Wi-Fi network shares the airtime.
- The NW-G5e is a Wi-Fi 5 gateway and typically reaches about 400 Mbps in the same room. Customers on Fiber 1 Gig or Fiber 2 Gig with an NW-G5e will not see their plan speed over Wi-Fi; offer the free swap to an NW-G5 (see "NW-G5e gateway overview and lights").

## Device and cable limits

- A device with a 1 Gbps network port cannot exceed about 940 Mbps, whatever the plan.
- Fiber 2 Gig at full speed needs a device with a 2.5 Gbps or faster port, plugged into the 2.5 Gbps LAN port on the NW-G5. The three 1 Gbps ports cap any single device at about 1 Gbps. Without such a device, the extra capacity is used when several devices are busy at once.
- Old Cat 5 cables can limit a connection to 100 Mbps. Ask the customer to check the print on the cable.
- USB network adapters, powerline adapters and VPNs all reduce speed.

## When a result is a real problem

Investigate when a wired test with a Cat 6 cable, on a capable device, is below 90% of the plan speed after a gateway restart. Ask for the test to be repeated using the method in "Running a speed test correctly" before you troubleshoot; most low results come from the test itself. Then follow "Slow internet speeds". For slowdowns only in the evening, see "Evening slowdowns and congestion".

## What to say to customers

Be direct: "Your plan delivers 1,000 Mbps to the gateway. Over Wi-Fi a phone usually gets 600 to 900 Mbps in the same room and less further away. A wired computer should get at least 900 Mbps." Avoid promising a Wi-Fi speed in a specific room.
