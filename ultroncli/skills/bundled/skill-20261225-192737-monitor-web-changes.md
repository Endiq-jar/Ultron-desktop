---
id: skill-20261225-192737-monitor-web-changes
name: Monitor Web Changes
description: Monitor a URL for changes and notify the user if the content updates.
trigger: monitor website, notify on change, track web page, watch site
created: 2026-12-25T19:27:37
updated: 2026-12-25T19:27:37
version: 2
uses: 0
successes: 0
tags: web, monitoring, alerts, automation
---

## Steps
1. Fetch the current content of the URL using 'web_read'.
2. Save a hash of the content to 'UData/cache/'.
3. Schedule a recurring check (or run manually) to compare hashes.
4. Alert the user if the hash changes.

