---
id: skill-20261225-192750-configure-firewall-rule
name: Configure Firewall Rule
description: Add a new rule to the Windows Firewall to allow or block a port/app.
trigger: open port, block app firewall, add firewall rule, allow connection
created: 2026-12-25T19:27:50
updated: 2026-12-25T19:27:50
version: 2
uses: 0
successes: 0
tags: network, security, firewall, windows
---

## Steps
1. Ask user for rule name, direction (In/Out), action (Allow/Block), and port/app.
2. Run 'pc_powershell' with elevation to create the rule.
3. Verify the rule exists in the firewall configuration.

