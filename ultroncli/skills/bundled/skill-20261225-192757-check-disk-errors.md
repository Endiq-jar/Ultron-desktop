---
id: skill-20261225-192757-check-disk-errors
name: Check Disk Errors
description: Check the hard drive or SSD for file system errors using chkdsk.
trigger: check disk, fix drive errors, chkdsk, disk health check
created: 2026-12-25T19:27:57
updated: 2026-12-25T19:27:57
version: 2
uses: 0
successes: 0
tags: system, health, disk, windows
---

## Steps
1. Run 'pc_powershell command="chkdsk C:"' (read-only mode first).
2. Analyze the output for errors.
3. If errors are found, ask the user to schedule a fix on next reboot.

