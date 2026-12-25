---
id: skill-20261225-192807-schedule-task
name: Schedule Task
description: Create a scheduled task in Windows to run a script or program periodically.
trigger: schedule task, run script daily, automate program, windows task scheduler
created: 2026-12-25T19:28:07
updated: 2026-12-25T19:28:07
version: 2
uses: 0
successes: 0
tags: system, automation, scheduling, windows
---

## Steps
1. Ask user for the program/script path, trigger time, and frequency.
2. Use 'pc_powershell' to create a scheduled task using 'Register-ScheduledTask'.
3. Verify the task is registered successfully.

