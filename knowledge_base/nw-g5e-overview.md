---
id: nw-g5e-overview
title: NW-G5e gateway overview and lights
category: equipment
applies_to: [NW-G5e]
status: current
last_reviewed: 2026-09-18
---

# NW-G5e gateway overview and lights

The NW-G5e is the older Northwind gateway: a black Wi-Fi 5 unit with four separate lights. We stopped installing it in 2025, but it is still in many homes, mostly on accounts connected before then. It works differently from the current NW-G5 in several ways that matter for troubleshooting, so always confirm the model before giving instructions.

## How to tell it apart from the NW-G5

| | NW-G5e | NW-G5 |
|---|---|---|
| Case | Black | White |
| Lights | Four lights: Power, Fiber, Internet, Wi-Fi | One light bar |
| Serial number | `NWG5E` and six digits | `NWG5` and seven digits |
| Admin page | `http://192.168.0.1` | `http://192.168.1.1` |
| Shown in the app | No | Yes, under Equipment |
| Connection login | PPPoE username and password | None, activated by serial |

If the customer cannot find gateway status in the Northwind app, that alone is a strong hint they have an NW-G5e. Ask them to describe the case colour and lights to confirm.

## The four lights

| Light | Normal | Not normal |
|---|---|---|
| Power | Solid green | Off: no power. Check the socket and the power cable |
| Fiber | Solid green | Off: no signal from the fiber terminal. Check the NW-ONT2 lights and the cable between the two boxes |
| Internet | Solid green | Orange: the gateway is not online; read the error code on the admin page under Status |
| Wi-Fi | Solid green, flickers with traffic | Off: Wi-Fi switched off with the button on the right side (E-108) |

The NW-G5e does not report errors to the app. Codes are read on the admin page; see "NW-G5e error codes". Some code numbers mean something different from the NW-G5, so never use the NW-G5 table for this model.

## Limitations

Explain these plainly when they are the reason a customer's request cannot be met:

- **Wi-Fi speed.** Wi-Fi 5 tops out at about 400 Mbps in the same room as the gateway, less further away. Customers on Fiber 1 Gig or Fiber 2 Gig will not see their plan speed over Wi-Fi with this model.
- **No mesh.** NW-M2 extenders do not pair with the NW-G5e.
- **No bridge mode.** A customer's own router can only be placed behind it using DMZ; see "Using your own router".
- **No firmware updates.** The NW-G5e receives no further updates, and some network upgrades reject it with E-109.
- **Separate Wi-Fi names.** It broadcasts the 2.4 GHz and 5 GHz bands as two networks rather than one combined name.
- **Connection login.** After a factory reset, the PPPoE login has to be entered again; see "NW-G5e reset procedure".

## Free swap to an NW-G5

Any customer with an NW-G5e can swap it for an NW-G5 at no charge. Offer the swap whenever:

- the customer's plan is faster than the NW-G5e can deliver over Wi-Fi
- they want NW-M2 extenders or bridge mode
- the gateway shows E-109, or E-106 returns within a week of a restart

The swap is done on a technician visit, because the account must be switched from the PPPoE login to the new gateway's serial number. Book it as an equipment swap; see "Booking a technician appointment". The technician takes the NW-G5e away, so the customer has nothing to return. Remind the customer that the new gateway has a different default Wi-Fi name, which the technician can change to the old one during the visit.

## Placement

The same rules apply as for any gateway: in the open, away from cabinets, microwaves and large metal objects, on a wall socket rather than a timer. The NW-G5e runs warm after weeks of continuous use; a regular restart in the right order (fiber terminal first) is the standard fix for slowness on this model.
