---
id: clean-windows-temp
name: Clean Windows temp junk
description: Reclaim disk space by clearing temp files, update caches and the recycle bin without touching user files
trigger: slow pc, free disk space, low storage, clean temp, junk files, disk full, out of space
created: 2026-12-19T00:00:00
updated: 2026-12-25T19:38:05
version: 2
uses: 0
successes: 0
tags: system, windows, cleanup
---

## Steps
1. Record free space first: `powershell -Command "Get-PSDrive C | Select-Object -ExpandProperty Free"` so the gain can be reported.
2. Close browsers and updaters first - their caches are locked while running.
3. Clear the user temp folder: delete `%LOCALAPPDATA%\Temp\*`, skipping any file that is in use (ignore access-denied, never force).
4. Clear Windows temp: delete `C:\Windows\Temp\*` (skip denied files; request elevation only if the user agrees).
5. Clear the Windows Update cache: `net stop wuauserv`, delete `C:\Windows\SoftwareDistribution\Download\*`, `net start wuauserv`.
6. Empty the Recycle Bin only after the user confirms: `powershell -Command "Clear-RecycleBin -Force"`.
7. Never delete documents, downloads, pictures or anything under the user profile outside Temp.
8. Re-check free space and report space gained before/after.

## Notes
- If almost nothing was freed, the disk is full of something else - use file search by size before trying bigger moves.

