---
id: skill-20261225-192951-manage-windows-features
name: Manage Windows Features
description: Enable or disable optional Windows features (e.g., WSL, Hyper-V).
trigger: enable wsl, turn on hyper-v, manage windows features, install optional features
created: 2026-12-25T19:29:51
updated: 2026-12-25T19:29:51
version: 2
uses: 0
successes: 0
tags: system, windows, configuration, features
---

## Steps
1. List all Windows features using 'pc_powershell'.
2. Ask user which feature to enable or disable.
3. Run 'Enable-WindowsOptionalFeature' or 'Disable-WindowsOptionalFeature' with elevation.

