---
id: faq-wifi-password
title: Wi-Fi name and password
category: faq
applies_to: [NW-G5, NW-G5e, NW-M2]
status: current
last_reviewed: 2026-08-04
facts: [device.NW-G5]
---

# Wi-Fi name and password

Questions about finding, changing and sharing the home Wi-Fi name (also called SSID) and password. The answers differ by gateway model. Confirm the model first: the NW-G5 is white with one light bar, the NW-G5e is black with four lights.

## Where do I find my Wi-Fi name and password?

If the customer has never changed them, they are printed on the label on the bottom of the gateway, together with the admin password. This applies to both models.

If the customer changed them and has forgotten the new password:

- **NW-G5:** the app shows the current Wi-Fi name and password under Equipment > Gateway > Wi-Fi settings, once the customer is signed in.
- **NW-G5e:** the app cannot show it. The customer can see it on the admin page at `http://192.168.0.1` under Wireless, from a device connected with a cable to a yellow port.

## Can an agent tell me my Wi-Fi password?

No. Agents cannot see the customer's Wi-Fi password. Point the customer to the app (NW-G5) or the admin page (NW-G5e) as above. Only if neither is possible, for example a forgotten Wi-Fi password and no access to the app, is a factory reset the fallback; see "NW-G5 gateway restart and factory reset" or "NW-G5e reset procedure".

## How do I change the Wi-Fi name or password?

**NW-G5:**

1. In the app, go to Equipment > Gateway > Wi-Fi settings. The admin page at `http://192.168.1.1` has the same option.
2. Enter the new name and password. Use at least 12 characters for the password.
3. Save. Wi-Fi restarts for about a minute, and every device has to join again with the new details.

Paired NW-M2 extenders pick up the new name and password automatically.

**NW-G5e:**

1. Open `http://192.168.0.1` and sign in with the admin password from the label.
2. Go to Wireless. The NW-G5e has separate settings for the 2.4 GHz and 5 GHz networks; change both.
3. Save and reconnect each device.

## Why do I have two Wi-Fi networks?

On an NW-G5e this is normal: it broadcasts 2.4 GHz and 5 GHz as two networks. An NW-G5 normally shows one combined name. A second network on an NW-G5 is usually the temporary 2.4 GHz network created in the app for setting up smart devices; see "2.4 GHz and 5 GHz Wi-Fi".

## How do I share the Wi-Fi with guests?

The simplest way is to give guests the Wi-Fi name and password from the app or the label. Customers who do not want to share their main password can change it after the visit, as described above, accepting that their own devices then need to join again.

## I changed the password and now a device will not connect

The device is still trying the old password. Ask the customer to open the Wi-Fi settings on that device, choose "forget this network", and join again with the new password. For devices without a screen, such as smart plugs, see "Smart home devices will not connect".

## Will a factory reset change my Wi-Fi name?

Yes. A factory reset returns the Wi-Fi name and password to the ones on the label. To get the old name back, follow "NW-G5 setup after a factory reset" or, for the NW-G5e, the last section of "NW-G5e reset procedure".

## Is my Wi-Fi password the same as my account password?

No. The Wi-Fi password lets devices join the home network. The account password signs in to the Northwind app. We never ask for the account password; see "Account security".
