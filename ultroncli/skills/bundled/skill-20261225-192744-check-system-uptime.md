---
id: skill-20261225-192744-check-system-uptime
name: Check System Uptime
description: Check how long the system has been running since the last boot.
trigger: system uptime, how long has my pc been on, boot time
created: 2026-12-25T19:27:44
updated: 2026-12-25T19:27:44
version: 2
uses: 0
successes: 0
tags: system, uptime, windows, status
---

## Steps
1. Run 'pc_powershell command="(Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime"'.
2. Format the output into days, hours, and minutes.
3. Display the uptime to the user.

