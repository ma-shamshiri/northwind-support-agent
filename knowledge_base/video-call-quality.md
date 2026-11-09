---
id: video-call-quality
title: Poor video call quality
category: troubleshooting
applies_to: [NW-G5, NW-G5e]
status: current
last_reviewed: 2026-08-05
facts: [plan.fiber-300.name, plan.fiber-300.speed]
---

# Poor video call quality

Customers working from home report frozen video, robotic audio, "your connection is unstable" warnings or being dropped from calls. A video call needs far less bandwidth than our plans provide; even our smallest plan, Fiber 300, has 300 Mbps in both directions. Problems therefore almost always come from Wi-Fi, the device, a VPN or the call service, not from the size of the connection.

## Questions to ask

- Which call app (work or personal), and on which device?
- Is it every call, or particular times or particular meetings?
- Does the customer see the problem, or do the other people say the customer is breaking up? This tells you whether the trouble is on the customer's download or upload side.
- Is the device on Wi-Fi or a cable? Which room?
- Is a work VPN running during calls?
- Are others in the home streaming, gaming or uploading at the same time?

## Upload matters

Calls send video as well as receive it. All our plans are symmetric, so upload equals download, and there is plenty of room. But Wi-Fi upload from a laptop far from the gateway is often much weaker than its download. If others say the customer freezes while incoming video looks fine, suspect the laptop's Wi-Fi signal.

Ask for a speed test on the same device in the same spot (see "Running a speed test correctly") and compare upload with download.

## Improve the Wi-Fi

1. Move closer to the gateway for one test call. If the problem disappears, it is coverage; see "Wi-Fi range and dead zones".
2. Use a cable if the laptop has an Ethernet port or a USB adapter. This is the most reliable fix for daily work calls.
3. On the NW-G5e, join the `-5G` network when near the gateway.
4. On the NW-G5, an NW-M2 extender can help a home office far from the gateway.

## VPNs

Work VPNs send all traffic through the employer's network, often far away. Call quality then depends on the VPN service. Ask the customer to try a call with the VPN off, if their employer allows it. If calls are fine without the VPN, the customer should contact their IT department. We cannot fix a third-party VPN.

## Other users and devices

A cloud backup, a large upload or several 4K streams can briefly saturate Wi-Fi in a busy home. Ask whether calls fail when someone else is active. Pausing backups during working hours often helps.

On the device itself, close unused browser tabs and apps, and check the laptop is plugged in; some laptops cut Wi-Fi power on battery.

## Check our side

Look at the connection history for disconnects during the reported call times. Disconnect events mean the whole connection dropped; follow "Intermittent connection drops" or "Disconnects at the same time every evening". No events means the connection to us was stable.

## When to escalate

Escalate to network support only if wired tests on the affected device show upload or download well below the plan, or the connection history shows drops at the call times. Include test results and times. Call problems over Wi-Fi with a stable history are not a network fault and do not qualify for a credit.
