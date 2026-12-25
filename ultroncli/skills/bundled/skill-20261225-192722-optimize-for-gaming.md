---
id: skill-20261225-192722-optimize-for-gaming
name: Optimize for Gaming
description: Optimize Windows for gaming and high performance by adjusting power plans and startup items.
trigger: gaming mode, optimize for games, boost performance, slow gaming
created: 2026-12-25T19:27:22
updated: 2026-12-25T19:27:22
version: 2
uses: 0
successes: 0
tags: performance, gaming, windows, speed
---

## Steps
1. Run 'pc_system view=startup' to identify unnecessary startup apps.
2. Ask user to confirm disabling specific startup items.
3. Use 'pc_powershell' to set the 'High Performance' power plan.
4. Clear temporary files using 'system_clean apply=true'.
5. Flush DNS cache for better network latency.
6. Clean Temp files to make the pc run smoother

