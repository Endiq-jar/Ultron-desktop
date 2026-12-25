---
id: skill-20261225-192744-find-recent-files
name: Find Recent Files
description: Find and list files modified within the last 24 hours.
trigger: recent files, what did i change, find new files, modified lately
created: 2026-12-25T19:27:44
updated: 2026-12-25T19:27:44
version: 2
uses: 0
successes: 0
tags: files, search, recent, history
---

## Steps
1. Use 'pc_file op=search' with a time-based filter or 'code_run' to check 'mtime'.
2. Sort files by modification time.
3. List the top 10 most recently changed files.

