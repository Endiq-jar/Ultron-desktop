---
id: skill-20261225-192737-check-battery-health
name: Check Battery Health
description: Check the health and capacity of a laptop battery.
trigger: battery health, check battery, how is my battery, laptop power health
created: 2026-12-25T19:27:37
updated: 2026-12-25T19:27:37
version: 2
uses: 0
successes: 0
tags: hardware, battery, laptop, health
---

## Steps
1. Run 'pc_powershell command="powercfg /batteryreport"'.
2. Read the generated HTML report using 'read_document'.
3. Summarize design capacity vs. full charge capacity for the user.

