---
id: skill-20261225-193005-monitor-uptime
name: Monitor Uptime
description: Monitor a server or website for uptime and notify if it goes down.
trigger: monitor server, is my site down, uptime check, server alert
created: 2026-12-25T19:30:05
updated: 2026-12-25T19:30:05
version: 2
uses: 0
successes: 0
tags: web, server, monitoring, uptime
---

## Steps
1. Ping the server or fetch the URL periodically.
2. Log the status (Up/Down) to 'UData/logs/'.
3. Alert the user immediately if the server is unreachable.

