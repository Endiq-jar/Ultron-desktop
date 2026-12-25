---
id: skill-20261225-192730-find-duplicate-files
name: Find Duplicate Files
description: Identify and list duplicate files in a folder based on content hash.
trigger: find duplicates, delete duplicate files, clean up copies, same files
created: 2026-12-25T19:27:30
updated: 2026-12-25T19:27:30
version: 2
uses: 0
successes: 0
tags: files, cleanup, duplicates, storage
---

## Steps
1. Scan the directory for all files.
2. Use 'code_run' to calculate MD5 hashes for each file.
3. Group files by hash and identify duplicates.
4. Report duplicates to the user and ask for deletion confirmation.

