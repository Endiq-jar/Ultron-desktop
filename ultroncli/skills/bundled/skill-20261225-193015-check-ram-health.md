---
id: skill-20261225-193015-check-ram-health
name: Check RAM Health
description: Check the health and performance of the system RAM.
trigger: is my ram okay, check memory health, ram test, memory errors
created: 2026-12-25T19:30:15
updated: 2026-12-25T19:30:15
version: 2
uses: 0
successes: 0
tags: system, hardware, ram, health
---

## Steps
1. Run 'pc_powershell command="Get-WmiObject Win32_PhysicalMemory"'.
2. Check for memory errors in the Windows Event Log.
3. Provide a summary of RAM usage and health.

