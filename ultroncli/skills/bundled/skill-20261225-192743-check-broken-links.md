---
id: skill-20261225-192743-check-broken-links
name: Check Broken Links
description: Crawl a website and identify any broken (404) links.
trigger: check for broken links, find 404s, website link checker
created: 2026-12-25T19:27:43
updated: 2026-12-25T19:27:43
version: 2
uses: 0
successes: 0
tags: web, seo, maintenance, links
---

## Steps
1. Use 'browser_open' to start at the homepage.
2. Extract all internal links.
3. Use 'web_read' or 'shell' to check the status code of each link.
4. Report broken links to the user.

