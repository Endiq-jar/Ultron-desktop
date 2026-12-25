---
id: skill-20261225-192951-safe-registry-clean
name: Safe Registry Clean
description: Clean up safe-to-remove registry entries (e.g., broken file associations).
trigger: clean registry, fix registry errors, safe registry cleanup
created: 2026-12-25T19:29:51
updated: 2026-12-25T19:29:51
version: 2
uses: 0
successes: 0
tags: system, maintenance, registry, windows
---

## Steps
1. Backup the registry using 'reg export'.
2. Scan for common safe-to-remove keys (e.g., MUICache, recent docs).
3. Ask user for confirmation before deleting.
4. Apply changes and provide a log.

