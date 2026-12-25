---
id: skill-20261225-193005-backup-database
name: Backup Database
description: Create a backup of a local database (e.g., SQLite, MySQL).
trigger: backup db, save database, export database, db backup
created: 2026-12-25T19:30:05
updated: 2026-12-25T19:30:05
version: 2
uses: 0
successes: 0
tags: data, backup, database, safety
---

## Steps
1. Identify the database file or service.
2. Run a dump command (e.g., 'sqlite3 .dump' or 'mysqldump').
3. Save the backup file to 'UData/cache/'.

