---
id: skill-20261225-192757-optimize-ssd-trim
name: Optimize SSD (Trim)
description: Optimize an SSD by sending a TRIM command to improve performance and longevity.
trigger: optimize ssd, trim drive, speed up ssd, ssd maintenance
created: 2026-12-25T19:27:57
updated: 2026-12-25T19:27:57
version: 2
uses: 0
successes: 0
tags: system, performance, ssd, storage
---

## Steps
1. Identify if the drive is an SSD.
2. Run 'pc_powershell command="Optimize-Volume -DriveLetter C -ReTrim"'.
3. Confirm completion to the user.

