---
id: skill-20261225-193015-manage-windows-services
name: Manage Windows Services
description: Start, stop, or restart Windows services.
trigger: restart service, stop windows service, start service, manage services
created: 2026-12-25T19:30:15
updated: 2026-12-25T19:30:15
version: 2
uses: 0
successes: 0
tags: system, windows, services, management
---

## Steps
1. List all services using 'pc_system view=services'.
2. Ask user for the service name and action (start/stop/restart).
3. Run 'pc_system op=service_manage' with elevation.
4. Confirm the service status.

