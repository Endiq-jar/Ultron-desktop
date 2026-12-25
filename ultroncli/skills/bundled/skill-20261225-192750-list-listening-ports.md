---
id: skill-20261225-192750-list-listening-ports
name: List Listening Ports
description: List all network ports currently listening for connections and their processes.
trigger: what ports are open, listening ports, check network connections, netstat
created: 2026-12-25T19:27:50
updated: 2026-12-25T19:27:50
version: 2
uses: 0
successes: 0
tags: network, security, ports, diagnostics
---

## Steps
1. Run 'pc_powershell command="netstat -ano | findstr LISTENING"'.
2. Map process IDs (PIDs) to process names using 'tasklist'.
3. Display a table of Port, Protocol, and Process Name.

