---
id: skill-20261225-192750-verify-file-integrity
name: Verify File Integrity
description: Calculate and verify the MD5 or SHA256 hash of a file.
trigger: verify file, check hash, sha256 check, md5 verify
created: 2026-12-25T19:27:50
updated: 2026-12-25T19:27:50
version: 2
uses: 0
successes: 0
tags: security, files, integrity, hash
---

## Steps
1. Ask user for the file path and the expected hash.
2. Use 'code_run' or 'pc_powershell' to calculate the file's hash.
3. Compare the calculated hash with the expected one.
4. Report if the file is authentic or corrupted.

