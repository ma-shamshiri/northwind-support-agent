---
id: outage-handling-procedure
title: Outage handling procedure
category: outages
applies_to: [NW-ONT2, NW-G5, NW-G5e]
status: current
last_reviewed: 2026-10-15
---

# Outage handling procedure

Use this procedure when a customer says their internet is down and suspects an outage. The key question is whether the problem is an area outage, affecting many homes, or a fault at a single home. The two are handled very differently: an area outage needs no home troubleshooting, while a single-home fault needs it before anything else.

## Step 1: verify and locate

1. Verify the customer with the account email and the service address.
2. Look up the service address in the outage view. See "Checking outage status".

## Step 2: outage listed for the address

If an active outage covers the address:

1. Tell the customer the outage is known, give the current ETA as an estimate, and point them to the Outages section in the app for updates.
2. Do not troubleshoot the home or book a technician.
3. Note the contact on the account and link it to the outage.
4. Explain that an outage credit can be requested after the outage if it lasted 4 hours or more on a calendar day; see "Outage credits".

For what to say and not to say, see "Outage communication and updates".

## Step 3: nothing listed, check the home

Ask the customer to read the lights on the fiber terminal (NW-ONT2):

- **LOS red:** no fiber signal reaching this home. Go to step 4.
- **PON flashing green for more than 10 minutes:** the terminal cannot register. Go to step 4.
- **PON solid green:** the fiber line is working. The problem is the gateway or the home. Follow "No internet connection at all".

Also check the connection history: when the gateway lost its connection, and whether it has reconnected since.

## Step 4: one home or several

A fiber fault at one home and the start of an unlisted area outage look the same from inside the home. Look for signs of a wider problem:

- other contacts in the last hour from the same area or street
- connection history of nearby accounts, if your console shows an area view
- the customer reports that neighbours are also offline
- construction work or a storm nearby

## Step 5a: likely area outage

If two or more homes in the same area lost service at about the same time, report a suspected outage to network support straight away, with the addresses, the times and the light states. Do not wait for more contacts. Tell the customer that the problem is being investigated as a possible outage and that the app will show it once confirmed.

## Step 5b: single home

If only this home is affected:

- With LOS red, follow "Red LOS light on the fiber terminal". Remind the customer not to unplug or bend the fiber cable.
- With PON flashing, restart the fiber terminal once; if it keeps flashing, escalate to network support.
- Book a technician visit when network support asks for one; see "Booking a technician appointment".

Collect the details in "Information to collect before escalating" before you hand the case over.

## Step 6: close the contact

Before ending the contact, tell the customer what happens next, who will contact them, and where to check status. Record on the account: lights reported, steps taken, outage reference or escalation reference.

## Credits for single-home faults

A single-home fault on our side is a service issue, not an outage, under the "Service credit policy". Do not use the outage reason code for it.
