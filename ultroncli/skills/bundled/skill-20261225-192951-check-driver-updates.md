---
id: skill-20261225-192951-check-driver-updates
name: Check Driver Updates
description: Check for outdated hardware drivers and provide a report.
trigger: check drivers, update drivers, find outdated drivers, driver report
created: 2026-12-25T19:29:51
updated: 2026-12-25T19:29:51
version: 2
uses: 0
successes: 0
tags: system, hardware, drivers, maintenance
---

## Steps
1. Run 'pc_powershell command="Get-WmiObject Win32_PnPSignedDriver"'.
2. Compare driver versions with online databases (if possible) or list all drivers.
3. Identify drivers with errors or missing signatures.

