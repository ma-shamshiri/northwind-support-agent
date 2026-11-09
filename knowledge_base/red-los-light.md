---
id: red-los-light
title: Red LOS light on the fiber terminal
category: troubleshooting
applies_to: [NW-ONT2, NW-G5, NW-G5e]
status: current
last_reviewed: 2026-09-11
facts: [device.NW-G5, appointment.windows]
---

# Red LOS light on the fiber terminal

LOS stands for "loss of signal". When the LOS light on the NW-ONT2 fiber terminal is red, no light is arriving through the fiber cable. The customer will have no internet at all, and an NW-G5 shows E-101 in the app. Restarting or resetting the gateway does not help, because the fault is on the fiber line before the gateway. Either there is an area fault, or the fiber to this home is damaged and needs a technician.

## Do not ask the customer to touch the fiber

Tell the customer clearly:

- Do not unplug the green fiber connector from the terminal or the wall outlet.
- Do not look into the end of a fiber cable or connector. The light inside can damage eyes even when it is invisible.
- Do not try to clean, straighten or reconnect the fiber.

Unplugging the fiber does not reset anything, and a dirty or scratched connector can turn a temporary fault into a permanent one.

## Step 1: check for an area outage

Look up the customer's service area in the outage status. A cut fiber in the street turns LOS red in every home it serves.

- **Active outage at the address:** tell the customer the estimated restoration time. No technician visit is needed; the repair is done on the street network. LOS turns off on its own once the repair is finished. Outage credits may apply; see "Outage credits".
- **No outage:** continue with step 2. If several customers on the same street call about red LOS within a short time, tell network support; it may be an area fault not yet on the status page.

## Step 2: simple checks the customer can do

Without touching the fiber connectors:

1. Ask whether any work was done recently near the terminal or the outside of the home: building work, new furniture, drilling, garden work near the cable route.
2. Ask the customer to look at the thin fiber cable between the wall outlet and the terminal. Is it sharply bent, pinched in a door or under furniture, or pulled tight? If so, ease it free so it runs in a gentle curve. Do not unplug it.
3. Power-cycle the terminal once: unplug its power adapter, wait 60 seconds, plug it back in. This rules out a terminal fault that shows as LOS.
4. Wait 2 minutes and read the lights again.

If LOS turns off and PON turns solid green, the connection is back. Ask the customer to call again if it returns.

## Step 3: book a technician

If LOS is still red with no area outage, book a technician visit. There is no charge for a visit to repair a fault.

- Offer the first available window, 08:00-12:00 or 13:00-17:00. See "Booking a technician appointment".
- Tell the customer an adult must be present and the technician needs access to the terminal and the place where the fiber enters the home.
- Note on the booking: "LOS red, no area outage", the time it started, and anything found in step 2.

If the fault started after building or garden work, ask the customer to note what was done; the technician may need to check the outside cable route.

## While waiting for the technician

The customer has no home internet until the repair. Suggest mobile data for urgent needs. Downtime from a confirmed fault on a single home's line is a service issue and may qualify for a credit under the "Service credit policy". Do not promise an amount before the cause is confirmed.

## LOS red with an NW-G5e

The NW-G5e shows E-101 and its Fiber light goes off. The steps are the same. Do not have the customer re-enter the PPPoE login; it is not related.
