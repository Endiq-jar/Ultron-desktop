---
id: skill-20261225-193005-restore-database
name: Restore Database
description: Restore a database from a backup file.
trigger: restore db, import database, recover database from backup
created: 2026-12-25T19:30:05
updated: 2026-12-25T19:30:05
version: 2
uses: 0
successes: 0
tags: data, backup, database, restore
---

## Steps
1. Ask user for the backup file path.
2. Run the restore command (e.g., 'sqlite3 < backup.sql').
3. Verify that the data has been restored.

