---
id: no-connection
title: No internet connection at all
category: troubleshooting
applies_to: [NW-G5, NW-G5e, NW-ONT2]
status: current
last_reviewed: 2026-09-11
facts: [device.NW-G5]
---

# No internet connection at all

Use this page when nothing in the home can get online: no device, wired or Wi-Fi, loads anything. If some devices work and others do not, see "One device cannot connect". If the connection works but keeps dropping, see "Intermittent connection drops".

The order below goes from the cheapest checks to the most involved. Do not skip the outage check: it saves the customer from restarting and resetting equipment during an area fault.

## 1. Check for an outage

Look up the customer's service area in the outage status. If there is an active outage covering their address:

- tell the customer, with the estimated restoration time shown
- explain that restarting equipment will not help
- note the contact on the account

See "Checking outage status" for what the status shows. Stop here unless the customer's problem started well before the outage.

## 2. Read the fiber terminal lights

Ask the customer to find the NW-ONT2 (the small box where the fiber enters the home) and read its four lights.

- **LOS red:** fiber fault. Follow "Red LOS light on the fiber terminal". No restart will fix it.
- **POWER off:** no power to the terminal. Check the adapter and the socket.
- **PON flashing for more than 10 minutes:** registration problem; see "NW-ONT2 fiber terminal lights".
- **LAN off:** the gateway is off or the cable between the two boxes is loose.
- **POWER, PON and LAN green, LOS off:** the fiber side is fine. Go to step 3.

## 3. Read the gateway lights

Confirm the gateway model first; see "NW-G5 gateway overview and lights" or "NW-G5e gateway overview and lights".

- **NW-G5, solid red:** read the error code in the app (Equipment > Gateway status) or at `http://192.168.1.1` and follow "NW-G5 error codes". Note that the app may not load without internet; the admin page works over the home Wi-Fi without it.
- **NW-G5, solid white:** the gateway reports it is online. The problem is likely between the gateway and the devices; go to step 5.
- **NW-G5e, Internet light orange:** read the code on the admin page at `http://192.168.0.1` under Status and follow "NW-G5e error codes".
- **Any gateway with no lights:** check its power.

## 4. Restart in the right order

The order depends on the model.

**NW-G5:** restart only the gateway. Unplug it for 30 seconds and plug it back in. The light bar pulses white and turns solid white within 3 minutes. See "NW-G5 gateway restart and factory reset".

**NW-G5e:** restart both, fiber terminal first.

1. Unplug the NW-ONT2 and the NW-G5e.
2. Wait 60 seconds.
3. Plug in the NW-ONT2 and wait until PON is solid green, about 2 minutes.
4. Plug in the NW-G5e. The Internet light turns green when it is online.

Restarting only the NW-G5e often brings back the same fault; see "NW-G5e reset procedure".

Do not suggest a factory reset at this stage. It erases settings and, on the NW-G5e, the connection login.

## 5. Gateway online but devices are not

If the gateway shows online but no device can browse:

- Ask the customer to connect one device with a cable to a yellow port. If the wired device works, the problem is Wi-Fi; check for E-110 (NW-G5) or E-108 (NW-G5e).
- If the customer uses their own router in bridge mode or DMZ, test with a device wired straight to the Northwind gateway. If that works, the customer's router is the problem; see "Using your own router".
- If devices show "connected, no internet" but some apps work, see "Websites not loading".

## When to escalate

Escalate to network support when the fiber terminal lights are normal, there is no outage, the gateway has been restarted in the right order and it still cannot get online, or shows E-103 15 minutes after a restart. Include the light states, error codes and steps tried; see "Information to collect before escalating". If a technician visit is needed, offer the first available slot.
