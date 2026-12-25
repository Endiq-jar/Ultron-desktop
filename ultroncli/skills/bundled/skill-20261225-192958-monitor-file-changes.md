---
id: skill-20261225-192958-monitor-file-changes
name: Monitor File Changes
description: Monitor a specific file for any changes and run a command when it updates.
trigger: watch file, run on save, monitor file, auto run command
created: 2026-12-25T19:29:58
updated: 2026-12-25T19:29:58
version: 2
uses: 0
successes: 0
tags: automation, dev, monitoring, files
---

## Steps
1. Ask user for the file path and the command to run.
2. Use 'code_run' to watch the file's modification time.
3. Execute the command whenever the file is saved.

