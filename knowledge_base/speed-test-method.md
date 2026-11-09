---
id: speed-test-method
title: Running a speed test correctly
category: troubleshooting
applies_to: [NW-G5, NW-G5e, fiber-300, fiber-1000, fiber-2000]
status: current
last_reviewed: 2026-10-02
facts: [plan.fiber-300.name, plan.fiber-300.speed, plan.fiber-1000.name, plan.fiber-1000.speed, plan.fiber-2000.name, plan.fiber-2000.speed]
---

# Running a speed test correctly

A speed test is only useful if it measures the connection rather than the Wi-Fi, the device or other traffic in the home. Many speed complaints turn out to be a phone test in a distant room. Walk the customer through this method before drawing conclusions or escalating, and ask them to read out the numbers.

## Before the test

1. Use a computer with an Ethernet port. A laptop with a USB Ethernet adapter works, but check the adapter's speed: many are limited to 1 Gbps or less.
2. Connect it directly to the gateway with a Cat 6 (or better) cable. Not through a switch, a powerline adapter or the customer's own router.
3. Pause other activity in the home: streaming, game downloads, cloud backups, video calls. Ask the customer to switch off Wi-Fi on the computer so the test cannot use it.
4. Switch off any VPN on the computer.
5. Close other browser tabs and applications that may be downloading.

## Which port to use

- **NW-G5:** for Fiber 300 and Fiber 1 Gig, any yellow LAN port. For Fiber 2 Gig, use the 2.5 Gbps LAN port and a computer whose Ethernet port is 2.5 Gbps or faster. A 1 Gbps port caps the result at about 940 Mbps whatever the plan.
- **NW-G5e:** any yellow port. Note that its ports are 1 Gbps, so on Fiber 2 Gig a single wired device will not exceed about 940 Mbps.

Never plug the computer into the fiber terminal directly; it will not get a connection.

## Running the test

1. Open a well-known browser speed test and choose a server close to the customer's area if the test allows it. Distant servers give lower results that have nothing to do with our network.
2. Run the test three times, a minute apart.
3. Note the download, upload and latency (ping) of each run, plus the date and time.

## Reading the results

Compare the best of the three results with the plan:

- Fiber 300 (300 Mbps): at least 270 Mbps wired is normal.
- Fiber 1 Gig (1,000 Mbps): at least 900 Mbps wired is normal, provided the computer and cable support it.
- Fiber 2 Gig (2,000 Mbps): at least 1,800 Mbps wired is normal on a 2.5 Gbps port; about 940 Mbps on a 1 Gbps port is a device limit, not a fault.

Upload should be similar to download, because all plans are symmetric. A result with good download but very low upload often points to a VPN or security software.

If the wired results are normal, the connection is fine and any slowness is Wi-Fi or the device. See "Slow internet speeds" and "Wi-Fi range and dead zones".

## Testing on Wi-Fi

Wi-Fi tests are useful for finding weak rooms, not for judging the connection. If the customer wants to test Wi-Fi, ask them to test next to the gateway first and then in the problem room, with the same device. Same-room results on an NW-G5 of 600-900 Mbps are typical for a modern device; on an NW-G5e about 400 Mbps is the practical maximum. A large drop between the two rooms is a coverage issue.

## What to record for escalation

When wired results are below 50% of the plan speed, record for each run: date, time, download, upload, ping, test server, computer port speed and gateway port used. This is what network support asks for first. For evening-only slowness, follow the three-evening rule in "Evening slowdowns and congestion".
