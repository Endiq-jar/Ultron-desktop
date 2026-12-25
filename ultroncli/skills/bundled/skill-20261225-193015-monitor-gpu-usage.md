---
id: skill-20261225-193015-monitor-gpu-usage
name: Monitor GPU Usage
description: Monitor real-time GPU usage, temperature, and memory.
trigger: check gpu usage, gpu temp, graphics card status, monitor gpu
created: 2026-12-25T19:30:15
updated: 2026-12-25T19:30:15
version: 2
uses: 0
successes: 0
tags: system, hardware, gpu, monitoring
---

## Steps
1. Use 'nvidia-smi' (if available) or 'pc_powershell' to query GPU stats.
2. Display usage percentage, temperature, and VRAM usage.
3. Log stats for 30 seconds.

