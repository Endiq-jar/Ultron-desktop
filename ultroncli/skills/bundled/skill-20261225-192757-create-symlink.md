---
id: skill-20261225-192757-create-symlink
name: Create Symlink
description: Create a symbolic link or directory junction for file organization.
trigger: create symlink, make junction, link folders, symbolic link
created: 2026-12-25T19:27:57
updated: 2026-12-25T19:27:57
version: 2
uses: 0
successes: 0
tags: files, organization, windows, symlink
---

## Steps
1. Ask user for the source path and the destination link path.
2. Run 'pc_powershell command="New-Item -ItemType SymbolicLink -Path [link] -Target [source]"'.
3. Verify the link works as expected.

