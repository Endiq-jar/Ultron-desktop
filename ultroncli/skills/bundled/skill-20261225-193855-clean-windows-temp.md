---
id: skill-20261225-193855-clean-windows-temp
name: Clean Windows Temp
description: Cleans temporary files from user and system directories to free up disk space.
trigger: low disk space, clean up pc, free up space, delete temp files, clean temp files, clear cache
created: 2026-12-25T19:38:55
updated: 2026-12-25T19:40:26
version: 2
uses: 0
successes: 0
tags: system, maintenance, cleanup, disk
---

## Steps
1. Close browsers and updaters
2. Delete %LOCALAPPDATA%\Temp\*
3. Delete C:\Windows\Temp\*
4. Clear Windows Update cache
5. Empty Recycle Bin
7. Identify temp directories (e.g., %LOCALAPPDATA%\Temp)
8. Attempt deletion of files
9. Handle locked file errors gracefully by skipping them

