---
id: nw-g5-overview
title: NW-G5 gateway overview and lights
category: equipment
applies_to: [NW-G5]
status: current
last_reviewed: 2026-09-18
facts: [device.NW-G5]
---

# NW-G5 gateway overview and lights

The NW-G5 is the gateway we install with every new connection. It is a white Wi-Fi 6 unit with a single light bar on the front. It connects to the NW-ONT2 fiber terminal with an Ethernet cable and provides Wi-Fi and wired connections for the home. Use this page to identify the model, explain the ports and read the light bar. For the older black gateway, see "NW-G5e gateway overview and lights".

## Identifying the NW-G5

- White case, one horizontal light bar on the front.
- Serial number on the label underneath, starting with `NWG5` followed by seven digits.
- The same label shows the default Wi-Fi name, Wi-Fi password and admin password.
- It is the only gateway that appears in the Northwind app under Equipment > Gateway status. If the customer sees their gateway status in the app, they have an NW-G5.

The NW-G5 is activated on the account by its serial number. It needs no connection login, unlike the NW-G5e.

## Ports on the back

| Port | Colour | Speed | Use |
|---|---|---|---|
| WAN | Blue | 10 Gbps | Cable from the NW-ONT2 fiber terminal only |
| LAN 1 | Yellow | 2.5 Gbps | Fastest wired port; use it for a computer or own router that needs more than 1 Gbps |
| LAN 2-4 | Yellow | 1 Gbps | TVs, consoles, desktop computers |

The power socket and the reset button sit next to each other on the back. Customers sometimes plug the fiber terminal cable into a yellow port by mistake; the gateway then shows E-102. On Fiber 2 Gig, a device on one of the 1 Gbps ports cannot go above about 940 Mbps; see "Running a speed test correctly".

## Light bar meanings

| Light bar | Meaning | What to do |
|---|---|---|
| Solid white | Online and working | Nothing; look elsewhere for the problem |
| Pulsing white | Starting up | Wait up to 3 minutes |
| Flashing amber | Resetting or installing a firmware update | Do not unplug; wait up to 10 minutes |
| Solid red | Error | Read the code in the app or at `http://192.168.1.1` and check "NW-G5 error codes" |
| Off | No power | Check the power cable and socket |

Flashing amber in the early morning is normally a firmware update; see "Gateway firmware updates". Solid red always comes with an error code, so ask for the code before suggesting anything.

## Wi-Fi

The NW-G5 broadcasts one Wi-Fi name that combines the 2.4 GHz and 5 GHz bands, and devices are moved between bands automatically. For smart devices that only work on 2.4 GHz, the app can create a temporary separate 2.4 GHz network; see "Smart home devices will not connect". Same-room Wi-Fi speeds are typically 600-900 Mbps on a modern device. For larger homes the NW-G5 supports NW-M2 mesh extenders; see "NW-M2 mesh extender setup".

## Admin page and app

Most settings are in the app under Equipment > Gateway. The admin page at `http://192.168.1.1` offers the same settings from a browser and asks for the admin password on the label. Bridge mode for customers using their own router is available on this model; see "Using your own router".

## Placement

Placement affects Wi-Fi coverage and temperature:

- Put it in the open, at table height or higher, near the middle of the home if the cable from the fiber terminal allows.
- Leave about 10 cm of free space on every side. Closed cabinets and stacking it on a TV box cause E-107 (overheating).
- Keep it away from microwaves, cordless phone bases, aquariums and large mirrors.
- Plug it into a wall socket or an always-on power strip, never a timer or a switched strip.

For coverage problems, see "Wi-Fi range and dead zones".
