---
id: skill-20261225-192730-bulk-rename-files
name: Bulk Rename Files
description: Rename multiple files in a directory by adding prefixes, suffixes, or replacing text.
trigger: rename all files, bulk rename, add prefix to files, change file names in bulk
created: 2026-12-25T19:27:30
updated: 2026-12-25T19:27:30
version: 2
uses: 0
successes: 0
tags: files, rename, batch, organization
---

## Steps
1. List files in the target directory using 'pc_file op=search'.
2. Ask user for the renaming pattern (prefix, suffix, or replacement).
3. Loop through files and use 'pc_file op=rename' to apply changes.
4. Verify the changes by listing the directory again.

