---
id: skill-20261225-192804-monitor-bandwidth
name: Monitor Bandwidth
description: Monitor real-time network bandwidth usage.
trigger: check internet usage, monitor bandwidth, what is using my internet, network speed monitor
created: 2026-12-25T19:28:04
updated: 2026-12-25T19:28:04
version: 2
uses: 0
successes: 0
tags: network, monitoring, performance, bandwidth
---

## Steps
1. Use 'pc_powershell' to query performance counters for network interfaces.
2. Calculate Send/Receive rates in Mbps.
3. Display a live-updating summary for 30 seconds.
4. Identify the process using the most bandwidth.

