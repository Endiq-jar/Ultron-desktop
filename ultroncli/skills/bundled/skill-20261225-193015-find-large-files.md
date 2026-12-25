---
id: skill-20261225-193015-find-large-files
name: Find Large Files
description: Find and list all files larger than 1GB to free up space.
trigger: find big files, what is taking up space, large file search, disk full help
created: 2026-12-25T19:30:15
updated: 2026-12-25T19:30:15
version: 2
uses: 0
successes: 0
tags: files, cleanup, storage, windows
---

## Steps
1. Use 'pc_file op=search' with a size filter or 'code_run' to scan the drive.
2. List files sorted by size (largest first).
3. Ask user if they want to delete or move any of them.

