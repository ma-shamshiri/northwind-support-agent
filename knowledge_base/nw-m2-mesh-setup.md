---
id: nw-m2-mesh-setup
title: NW-M2 mesh extender setup
category: equipment
applies_to: [NW-M2, NW-G5, fiber-2000]
status: current
last_reviewed: 2026-10-05
facts: [device.NW-G5, plan.fiber-2000.name]
other_amounts: ["$5", "$60"]
---

# NW-M2 mesh extender setup

The NW-M2 is a mesh extender that carries the gateway's Wi-Fi to rooms it does not reach well. Paired extenders share the gateway's Wi-Fi name and password, and devices move between them automatically. The NW-M2 works only with the NW-G5. It cannot pair with the older NW-G5e; customers with an NW-G5e who want mesh Wi-Fi need the free swap described in "NW-G5e gateway overview and lights".

## Who gets one and what it costs

- One NW-M2 is included with Fiber 2 Gig at no extra charge.
- On any plan, additional extenders cost $5 per month each, added to the monthly invoice.
- Extenders are rental equipment. When the customer cancels, they are returned with the gateway; an unreturned NW-M2 is charged $60. See "Returning equipment".

Before ordering an extender for a customer, check that their gateway is an NW-G5 and that the problem really is coverage. An extender does not fix a slow connection that is also slow next to the gateway; see "Slow internet speeds".

## Pairing a new extender

1. Plug the NW-M2 into a wall socket within a few metres of the gateway. Its light pulses white while it starts.
2. Press the WPS button on the front of the NW-G5.
3. Within 2 minutes, press the pair button on the NW-M2.
4. Wait until the extender's light turns solid white, usually within 2 minutes. It is now paired.
5. Unplug it and move it to its final location. It reconnects on its own.

Customers can also add an extender in the app under Equipment > Gateway > Extenders, which walks through the same steps. After a gateway factory reset, every extender has to be paired again; see "NW-G5 setup after a factory reset".

## Choosing the location

The extender needs a good signal from the gateway to pass on. Placing it in the dead zone itself is the most common mistake.

- Put it about halfway between the gateway and the area with poor Wi-Fi.
- Keep at most one floor or two interior walls between the extender and the gateway.
- Use an open spot at table height, not behind a TV, inside a cupboard or on the floor.
- With two extenders, place each one within reach of the gateway where possible, rather than chaining one behind the other.

## Extender light meanings

| Light | Meaning | What to do |
|---|---|---|
| Solid white | Paired, good signal from the gateway | Nothing |
| Pulsing white | Starting or waiting to pair | Wait, or run the pairing steps |
| Solid amber | Paired, but the signal from the gateway is weak | Move it one room closer to the gateway |
| Solid red | Not connected to the gateway | Check the gateway is online, then pair again |

## When it still does not work

- **Light stays red after pairing again:** move the extender next to the gateway and pair there. If it fails even next to the gateway, the extender may be faulty; send a replacement.
- **Devices stay on a weak signal:** some older phones and laptops hold on to a distant access point. Turning Wi-Fi off and on again on the device usually moves it.
- **Customer has a cabled home:** an NW-M2 can also connect to a yellow LAN port on the gateway with an Ethernet cable, which gives the best speed. Pair it first as above, then connect the cable.

For broader coverage advice, see "Wi-Fi range and dead zones".
