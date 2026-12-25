---
id: skill-20261225-192750-clean-context-menu
name: Clean Context Menu
description: Remove unnecessary items from the Windows right-click context menu.
trigger: clean right click menu, fix context menu, remove menu items
created: 2026-12-25T19:27:50
updated: 2026-12-25T19:27:50
version: 2
uses: 0
successes: 0
tags: system, cleanup, windows, registry
---

## Steps
1. Use 'pc_powershell' to scan registry keys for context menu handlers.
2. List suspicious or non-standard entries to the user.
3. Ask for confirmation to disable specific entries.
4. Apply changes to the registry (with backup).

