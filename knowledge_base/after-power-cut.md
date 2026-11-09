---
id: after-power-cut
title: Internet not working after a power cut
category: troubleshooting
applies_to: [NW-G5, NW-G5e, NW-ONT2]
status: current
last_reviewed: 2026-10-08
---

# Internet not working after a power cut

After a power cut, the fiber terminal (NW-ONT2) and the gateway both have to start again and reconnect to our network. This normally takes up to five minutes. When it does not come back, the cause is usually the start order, a tripped socket, or a wider outage in the area that also affected our equipment.

The NW-ONT2 and the gateways have no battery backup. During a power cut at home the internet is off, whatever the state of our network.

## Questions to ask

- Is power back in the whole home? Are other appliances on the same sockets working?
- How long ago did power return?
- Was it only this home, or the street or neighbourhood?
- What lights do the fiber terminal and the gateway show now?

## Check the power to our equipment

1. Ask the customer to check that both the fiber terminal and the gateway have lights on.
2. If one is dark, check the socket: a power strip may have its own switch or overload button, and a tripped breaker may only cover some rooms.
3. Surge protectors sometimes cut off after a power spike and need resetting.

If a unit stays dark on a socket that works for other appliances, its power adapter may have failed. Note which unit and escalate for a replacement.

## Restart in the right order

If both units have power but there is no internet:

1. Unplug both the fiber terminal and the gateway.
2. Wait 60 seconds.
3. Plug in the fiber terminal first and wait for its PON light to be solid green, about 2 minutes.
4. Then plug in the gateway.
   - **NW-G5:** the light bar pulses white, then turns solid white within about 3 minutes.
   - **NW-G5e:** the Internet light turns solid green. The order matters most for this model; see "NW-G5e reset procedure".

Do not factory reset a gateway after a power cut. It will not help and it erases the customer's settings.

## Read the lights

- **PON flashing green on the fiber terminal for more than 10 minutes:** it cannot register with the network. Check for an outage (next section).
- **LOS red on the fiber terminal:** no fiber signal. Check for an outage; if there is none, follow "Red LOS light on the fiber terminal".
- **NW-G5 solid red:** read the error code in the app or on `http://192.168.1.1`. E-103 is common straight after power returns and usually clears; see "NW-G5 error codes".
- **NW-G5e Internet light orange:** see "NW-G5e error codes".

## Area power cuts

When a whole neighbourhood loses power, our street cabinets can also be affected. They often recover on their own once mains power is stable, but some need a field visit. Check the Outages section and the outage view for the customer's area; see "Checking outage status". If an outage is listed, give the customer the estimated restoration time and do not book a technician for the home.

If the area power cut was widespread and there is no listed outage yet, wait 30 minutes and check again before escalating, since outages are often added shortly after power returns.

## When to escalate

Escalate to network support if, after the restart in the right order and with no listed outage, the PON light keeps flashing, the NW-G5 shows E-103 for more than 15 minutes, or a unit does not power on. Include the light states and the time power returned. Outage credits apply only to area outages, not to a power cut in the customer's home.
