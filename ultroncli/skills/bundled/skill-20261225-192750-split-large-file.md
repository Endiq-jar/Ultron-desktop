---
id: skill-20261225-192750-split-large-file
name: Split Large File
description: Split a large file into smaller chunks of a specific size.
trigger: split file, break up large file, divide file into parts
created: 2026-12-25T19:27:50
updated: 2026-12-25T19:27:50
version: 2
uses: 0
successes: 0
tags: files, utility, split, storage
---

## Steps
1. Ask user for the file path and the desired chunk size (e.g., 100MB).
2. Use 'code_run' to read and write the file in chunks.
3. Save chunks with a numbered suffix (e.g., file.part1).
4. Confirm the number of chunks created.

