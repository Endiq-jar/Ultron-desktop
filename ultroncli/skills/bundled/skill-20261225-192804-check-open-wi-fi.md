---
id: skill-20261225-192804-check-open-wi-fi
name: Check Open Wi-Fi
description: Scan for available Wi-Fi networks and identify open (unsecured) ones.
trigger: find open wifi, scan for networks, check wifi security, public wifi scan
created: 2026-12-25T19:28:04
updated: 2026-12-25T19:28:04
version: 2
uses: 0
successes: 0
tags: network, wifi, security, scan
---

## Steps
1. Run 'pc_powershell command="netsh wlan show networks"'.
2. Parse the output for 'Authentication: Open'.
3. List the SSIDs of open networks and warn the user about security risks.

