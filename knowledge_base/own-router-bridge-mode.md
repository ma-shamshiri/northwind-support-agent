---
id: own-router-bridge-mode
title: Using your own router
category: equipment
applies_to: [NW-G5, NW-G5e]
status: current
last_reviewed: 2026-07-22
facts: [device.NW-G5]
---

# Using your own router

Some customers prefer their own Wi-Fi router or mesh system, often because they already own one or want advanced settings. This is allowed, but the Northwind gateway always stays connected: the network recognises the NW-G5 by its serial number and the NW-G5e by its connection login. A customer's router goes behind the gateway, never directly on the NW-ONT2 fiber terminal.

How it is done depends on the gateway model. Confirm the model first; see "NW-G5 gateway overview and lights".

## What we support

- We support the Northwind gateway and its connection to our network.
- We help the customer switch bridge mode (NW-G5) or DMZ (NW-G5e) on and off.
- We do not configure, troubleshoot or recommend third-party routers. If the gateway is online and a test device wired directly to it works, the problem is in the customer's equipment, and they should contact its manufacturer.

Explain this boundary at the start so the customer knows what to expect.

## Bridge mode on the NW-G5

In bridge mode the NW-G5 stops acting as a router: its Wi-Fi switches off and it passes the internet connection straight to the customer's router, which then hands out addresses and runs the Wi-Fi.

1. Connect the customer's router to the 2.5 Gbps yellow LAN port on the NW-G5 with an Ethernet cable, from the router's WAN or internet port.
2. In the app, go to Equipment > Gateway > Advanced > Bridge mode and switch it on. The admin page at `http://192.168.1.1` has the same setting.
3. The NW-G5 restarts. The light bar stays solid white once it is back.
4. Set the customer's router to get its internet address automatically (DHCP). No username or password is needed.

Things to tell the customer:

- The NW-G5's Wi-Fi and any NW-M2 extenders stop working in bridge mode. Extenders only pair with our gateway, not with a third-party router.
- The other yellow ports stop working; plug wired devices into the customer's own router instead.
- The app still shows gateway status and error codes, so we can still help with the fiber side.
- On Fiber 2 Gig, the customer's router needs a 2.5 Gbps or faster WAN port to pass on the full speed.

To undo it, switch bridge mode off in the app. If the customer cannot reach the app or admin page, a factory reset also turns bridge mode off; see "NW-G5 gateway restart and factory reset".

## DMZ on the NW-G5e

The NW-G5e has no bridge mode. The closest option is DMZ, which forwards all incoming traffic to one device, the customer's router.

1. Connect the customer's router to a yellow port on the NW-G5e.
2. Open `http://192.168.0.1`, sign in with the admin password from the label, and find the address the NW-G5e gave the router under Connected devices.
3. Under Advanced > DMZ, enter that address and save.
4. Ask the customer to switch off the NW-G5e's Wi-Fi with the button on its right side to avoid two networks competing.

The customer's router is still behind a second router, so some games and VPNs may report a "double NAT" or strict connection type. There is no fix for this on the NW-G5e. If it matters to the customer, offer the free swap to an NW-G5, which supports full bridge mode.

## Common problems

- **No internet on the customer's router after bridge mode:** check the cable is in the 2.5 Gbps port and the router is set to DHCP, not PPPoE. Restart the customer's router.
- **Customer asks for the PPPoE login to use on their router:** only the NW-G5e uses one, and it must stay on the NW-G5e. We do not support moving the login to a third-party router.
- **Customer wants to remove the gateway entirely:** not supported on either model. The gateway is how the account is identified on the network.
