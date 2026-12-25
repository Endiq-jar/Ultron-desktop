---
id: skill-20261225-192730-monitor-temperature
name: Monitor Temperature
description: Check and monitor CPU/GPU temperatures to prevent overheating.
trigger: is my pc hot, check temperature, cpu temp, overheating
created: 2026-12-25T19:27:30
updated: 2026-12-25T19:27:30
version: 2
uses: 0
successes: 0
tags: system, health, temperature, hardware
---

## Steps
1. Use 'pc_powershell' to query WMI temperature sensors.
2. Log temperatures to 'UData/system/temp_log.txt'.
3. Alert the user if temperatures exceed 80°C.
4. Suggest closing high-load processes if necessary.

