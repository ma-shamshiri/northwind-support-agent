---
id: nw-ont2-lights
title: NW-ONT2 fiber terminal lights
category: equipment
applies_to: [NW-ONT2]
status: current
last_reviewed: 2026-08-27
---

# NW-ONT2 fiber terminal lights

The NW-ONT2 is the small fiber terminal where the fiber cable enters the home, usually mounted on a wall near where the line comes in. It converts the light signal into an Ethernet connection for the gateway. Every Northwind home has one, whichever gateway model is installed. It belongs to the property: it stays when the customer moves or cancels, it is never returned and never charged for.

Reading its four lights is often the quickest way to tell whether a problem is on the fiber line or inside the home.

## The four lights

| Light | Normal | Other states |
|---|---|---|
| POWER | Solid green | Off: no power |
| PON | Solid green | Flashing green: registering with the network. Off: no registration |
| LOS | Off | Red: no fiber signal reaching the terminal |
| LAN | Green | Off: no working connection to the gateway |

A healthy terminal shows POWER, PON and LAN green with LOS off. Ask the customer to read each light in turn; customers often describe "a red light" without saying which.

## POWER off

1. Check that the power adapter is plugged into the wall and into the terminal.
2. Check the socket with another device, such as a phone charger.
3. Make sure it is not on a timer, smart plug or switched power strip.

If the socket works and POWER stays off, the terminal or its adapter has failed. Book a technician visit; there is no charge for replacing it.

## PON flashing

Flashing green means the terminal is registering with our network. This is normal for about 2 minutes after the terminal is powered on. If PON keeps flashing for more than 10 minutes:

- Check the Outages section in the app for the customer's service area. Maintenance or an area fault can stop registration.
- If there is no outage, ask the customer to unplug the terminal's power for 60 seconds and plug it back in.
- If it still flashes after another 10 minutes, escalate to network support with the account and the time the problem started. Registration problems are resolved on our side, not in the home.

## LOS red

A red LOS light means no light is reaching the terminal through the fiber. Nothing the customer does with the gateway will fix it. Follow "Red LOS light on the fiber terminal". In short: check for an area outage, make sure the fiber cable is not bent or crushed, and book a technician if there is no outage. Never ask the customer to unplug or clean the green fiber connector.

## LAN off

LAN off means the terminal does not see the gateway on its Ethernet port.

1. Check that the gateway is powered on.
2. Follow the Ethernet cable from the terminal's LAN port to the gateway. On an NW-G5 it must be in the blue WAN port; on an NW-G5e, the port labelled WAN.
3. Unplug and reconnect both ends until they click.
4. Try a different Ethernet cable if the customer has one.

On an NW-G5 this situation usually also shows E-102 in the app. If LAN stays off with a known-good cable and a powered gateway, the gateway port may have failed; book a technician visit to replace the gateway.

## When all lights look normal

If POWER, PON and LAN are green and LOS is off, the fiber line and terminal are working. The problem is in the gateway or the home network. Continue with the gateway's lights; see "NW-G5 gateway overview and lights" or "NW-G5e gateway overview and lights".
