---
id: wifi-bands
title: 2.4 GHz and 5 GHz Wi-Fi
category: troubleshooting
applies_to: [NW-G5, NW-G5e]
status: current
last_reviewed: 2026-09-18
facts: [device.NW-G5]
---

# 2.4 GHz and 5 GHz Wi-Fi

Both Northwind gateways broadcast Wi-Fi on two frequency bands. Customers rarely need to think about this, but it explains many questions about speed in distant rooms and devices that refuse to join. This page covers the difference between the bands and how each gateway model handles them.

## How the two bands differ

- **5 GHz** is fast and less crowded, but its signal weakens quickly through walls and floors. It gives the best results in the same room as the gateway or one room away.
- **2.4 GHz** reaches further and passes walls better, but it is slower and shared with neighbours' networks, Bluetooth, baby monitors and microwave ovens. Expect much lower speeds on it, often well under 100 Mbps in a busy building.

Neither band is "better" in general. A laptop two rooms away may get a more stable connection on 2.4 GHz; a TV next to the gateway should be on 5 GHz.

## How the NW-G5 handles the bands

The NW-G5 combines both bands under one Wi-Fi name by default. This is called band steering: the gateway moves each device to the band that suits it, based on signal strength and what the device supports. Devices switch bands on their own as the customer moves around the home, without dropping the connection in most cases.

Customers cannot see which band a device uses from the Wi-Fi name. In the Northwind app, Equipment > Gateway > Connected devices lists each device with its current band.

Band steering cannot be switched off permanently on the NW-G5. When a device only works on 2.4 GHz and will not join the combined network, use the temporary 2.4 GHz network instead (next section).

## Temporary 2.4 GHz network on the NW-G5

Some smart home devices (plugs, cameras, doorbells) can only join a 2.4 GHz network and get confused by a combined name during setup. The app can create a separate network for them:

1. In the Northwind app, go to Equipment > Gateway > Wi-Fi settings > Smart device setup.
2. Turn on the temporary 2.4 GHz network. It appears with the normal Wi-Fi name followed by `-setup`.
3. Set up the device on that network.
4. Turn the temporary network off when done, or leave it; it switches itself off after 24 hours.

Devices set up this way keep working afterwards, because the main network also carries 2.4 GHz under the same password. For the full procedure, see "Smart home devices will not connect".

## How the NW-G5e handles the bands

The older NW-G5e has no band steering. It broadcasts two separate Wi-Fi names: the name on the label for 2.4 GHz and the same name ending in `-5G` for 5 GHz. The customer chooses the band by choosing the network.

Advice for NW-G5e customers:

- join `-5G` on phones, laptops and TVs near the gateway
- use the 2.4 GHz name for distant rooms and smart home devices
- do not give both networks different passwords unless the customer wants that; it causes confusion later

The NW-G5e is Wi-Fi 5 and reaches about 400 Mbps over Wi-Fi in the same room at best. Customers on faster plans who want better Wi-Fi can have a free swap to an NW-G5, booked as a technician visit.

## When the band is the problem

Suspect the band when a device is fast near the gateway but slow or unstable two rooms away (it is probably still on 5 GHz at the edge of range, or stuck on a crowded 2.4 GHz channel). Restarting the gateway lets it pick fresh channels. For coverage problems, continue with "Wi-Fi range and dead zones".
