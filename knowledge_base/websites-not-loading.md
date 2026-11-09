---
id: websites-not-loading
title: Websites not loading
category: troubleshooting
applies_to: [NW-G5, NW-G5e]
status: current
last_reviewed: 2026-07-14
---

# Websites not loading

Use this page when devices show a Wi-Fi connection but websites fail to load, load only partly or show errors such as "server not found" or "DNS address could not be found". The gateway is usually online in these cases; the fault is name lookup (DNS), one website, or the device.

## Narrow it down

Ask the customer:

- Do no websites load, or only some? Which ones?
- Is it one device or every device? Phones on mobile data do not count; ask them to turn mobile data off for the test.
- Do apps such as video streaming or messaging still work?
- What does the error message say?

| What the customer sees | Most likely cause |
|---|---|
| One website fails, others load | The website itself, or a block on the device |
| Nothing loads on any device, gateway light normal | DNS or gateway; restart the gateway |
| Nothing loads on one device only | Device settings, VPN or DNS cache on that device |
| Apps work but browsers do not | Browser extension, proxy or cached data |

## Check the gateway first

On the NW-G5, the light bar should be solid white; on the NW-G5e, the Internet light should be solid green. If not, see "No internet connection at all". Then check the Outages section in the app for the customer's area.

If the gateway looks normal and every device fails, restart the gateway once. This clears its own name cache and fixes most whole-home cases.

## One website fails

1. Ask the customer to try the website on another device and on mobile data.
2. If it fails everywhere, including mobile data, the website is down. There is nothing we can do; suggest trying later.
3. If it fails only on our connection, collect the website address and the exact error, and escalate to network support. Do not promise a fix; some websites block certain address ranges.

## Flush the DNS cache on the device

When one device fails and others work, clear its stored name lookups:

- **Windows:** open Command Prompt and run `ipconfig /flushdns`, then restart the browser.
- **Mac:** restart the Mac; this is simpler than a terminal command for most customers.
- **Phones and tablets:** turn airplane mode on for 10 seconds and off again, or restart.
- **TVs and consoles:** unplug from power for one minute.

Also ask the customer to try a different browser or a private browsing window, which rules out extensions and cached data.

## Custom DNS settings

Our gateways hand out Northwind DNS servers automatically. Customers sometimes change this on the device or on the gateway to use a public DNS service. That is allowed, but it is the first thing to undo when lookups fail.

- **On a device:** set DNS back to automatic in the network settings.
- **On the NW-G5:** in the app, Equipment > Gateway > Advanced > DNS. Set it to Automatic (Northwind).
- **On the NW-G5e:** admin page `http://192.168.0.1`, Internet > DNS. Choose Automatic.

If the customer wants to keep a custom DNS service, explain that we cannot support lookup problems caused by a third-party service, and test with the automatic setting to show where the fault lies.

## Security software and parental controls

Antivirus suites, ad blockers and parental control apps can block sites or slow lookups. Ask the customer to pause them for a test. On the NW-G5, parental controls in the app can also block categories of websites for specific devices; check Equipment > Gateway > Parental controls.

## Escalate

Escalate to network support when lookups fail for every device after a gateway restart, with automatic DNS, and no outage is listed. Include the error messages, a few example websites and the time it started. See "Information to collect before escalating".
