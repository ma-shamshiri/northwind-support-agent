---
id: nw-g5e-reset
title: NW-G5e reset procedure
category: equipment
applies_to: [NW-G5e]
status: current
last_reviewed: 2026-10-12
---

# NW-G5e reset procedure

The NW-G5e is the older black gateway with four separate lights (Power, Fiber, Internet, Wi-Fi). We stopped installing it in 2025, but many customers still have one. Its reset procedure is different from the NW-G5: the reset hole is underneath, it must be held much longer, and the gateway needs its connection login entered again afterwards. Do not read NW-G5 instructions to an NW-G5e customer.

How to tell them apart: the NW-G5e is black and its serial number starts with `NWG5E` followed by six digits. The NW-G5 is white with one light bar.

## Restart the NW-G5e

1. Unplug the power cable from the fiber terminal (NW-ONT2) and from the gateway.
2. Wait 60 seconds.
3. Plug the fiber terminal back in first and wait until its PON light is solid green, about 2 minutes.
4. Then plug the gateway back in. The Internet light turns solid green when it is online.

The order matters: the NW-G5e keeps its session with the fiber terminal, and restarting only the gateway often brings back the same fault.

## Factory reset the NW-G5e

Only after a restart has not helped. The reset erases the Wi-Fi name and password, and also the connection login (PPPoE username and password) the NW-G5e needs to get online.

1. Before the reset, make sure you can give the customer their connection login. It is on the account under Connection details. If you cannot see it, stop and escalate; without the login the gateway will not reconnect.
2. Power-cycle the fiber terminal as in the restart steps above.
3. Turn the gateway over and find the pinhole marked RESET on the bottom.
4. Press and hold it with a paperclip for 30 seconds, until all four lights flash together.
5. Release. The gateway restarts, which takes about 3 minutes.

## Enter the connection login

After the reset, the Internet light stays orange until the login is entered.

1. Connect a device to the Wi-Fi name on the label, or with a cable to a yellow port.
2. Open `http://192.168.0.1` (not 192.168.1.1, which is the NW-G5 address).
3. Sign in with the admin password from the label.
4. Go to Internet > Connection and enter the PPPoE username and password from the account. They are case sensitive.
5. Save. The Internet light turns solid green within a minute.

If the light stays orange, the gateway shows E-104 on the status page; see "NW-G5e error codes".

## Set the Wi-Fi name again

On the same admin page, go to Wireless and set the customer's previous Wi-Fi name and password so their devices reconnect on their own. The NW-G5e cannot pair NW-M2 extenders; customers who want mesh Wi-Fi need an NW-G5. That is a free equipment swap, booked as a technician visit.
