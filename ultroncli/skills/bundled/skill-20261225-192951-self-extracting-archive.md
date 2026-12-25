---
id: skill-20261225-192951-self-extracting-archive
name: Self-Extracting Archive
description: Create a self-extracting ZIP archive (.exe) for easy sharing.
trigger: create sfx, self extracting zip, make exe from files
created: 2026-12-25T19:29:51
updated: 2026-12-25T19:29:51
version: 2
uses: 0
successes: 0
tags: files, utility, archive, sharing
---

## Steps
1. Zip the target files using 'pc_file op=zip'.
2. Use a tool like '7-Zip' or a Python script to prepend a stub.
3. Save the .exe to 'UData/cache/'.

