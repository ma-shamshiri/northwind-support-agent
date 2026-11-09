---
id: before-escalating
title: Information to collect before escalating
category: troubleshooting
applies_to: [NW-G5, NW-G5e, NW-ONT2, NW-M2]
status: current
last_reviewed: 2026-10-01
facts: [device.NW-G5]
---

# Information to collect before escalating

An escalation that arrives with the right details is handled in one pass; one without them goes back to the customer and costs a day. Collect the items below before you hand a case to network support, provisioning or a team lead. You do not need every item for every case; the sections say what matters for each type.

## Always

- Customer identity verified by the account email plus the service address. Never ask for the account password or a full card number.
- Service address and service area (Riverside, Hillcrest, Lakeview or Maple Grove).
- The customer's own words for the problem, in one or two sentences.
- When it started, and whether it is constant, intermittent or at particular times.
- A contact time that suits the customer. The human support team works 08:00-20:00 local time, every day.

## Equipment

- Gateway model: NW-G5 (white, one light bar) or NW-G5e (black, four lights).
- Gateway serial number from the label on the bottom. NW-G5 serials start with `NWG5` and seven digits; NW-G5e serials start with `NWG5E` and six digits. Compare it with the device on the account and note any difference.
- Number of NW-M2 extenders, if any.
- Whether the customer uses their own router behind our gateway.

## Lights and codes

Ask the customer to read the lights while you are on the line, not from memory:

- **NW-ONT2:** POWER, PON, LOS and LAN, each as off, green, flashing or red.
- **NW-G5:** light bar colour and whether it is solid, pulsing or flashing, plus the error code from the app (Equipment > Gateway status) or `http://192.168.1.1`.
- **NW-G5e:** the four lights (Power, Fiber, Internet, Wi-Fi) and any code from the Status page at `http://192.168.0.1`.

## History and context

- Connection history: number and times of disconnect events over the last week. Copy the pattern ("2-3 drops every evening 20:00-22:00, 4 evenings").
- Whether an outage or planned maintenance is listed for the area, now or at the reported times; see "Checking outage status".
- Previous contacts and escalations on the account for the same problem.
- Recent changes: new gateway, factory reset, move, plan change, new devices.

## Steps already tried

List each step and its result. At minimum, for connection problems:

1. Restart in the right order (fiber terminal first for the NW-G5e).
2. Cables checked and reseated, including the blue WAN port on the NW-G5.
3. Power checked: wall socket, no timer or smart plug.
4. Wired test, if the problem is speed or drops; see "Running a speed test correctly".

Do not ask a customer to factory reset only so the escalation has something to show; a reset erases settings and rarely helps with line faults.

## Speed and latency cases

- Plan name and speed.
- At least three wired test results with date, time, download, upload and ping, on a device connected with a Cat 6 cable.
- For evening problems, how many evenings fell below 50% of the plan speed.

## Where to send it

- **Network support:** line faults, repeated disconnects confirmed in the history, wired speeds well below plan, red LOS with no outage.
- **Provisioning:** activation problems, serial number mismatches (NW-G5 E-104), NW-G5e connection login problems.
- **Team lead:** credits that would exceed the hard limits, complaints, or anything outside the normal process.
- **Operator approval:** credits above the agent's limit; see "Service credit policy".

Tell the customer which team has the case and that they will be contacted; do not promise a resolution time you have not been given.
