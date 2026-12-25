---
id: skill-20261225-193015-extract-links
name: Extract Links
description: Extract all hyperlinks from a web page.
trigger: get all links from page, extract urls, list links on website
created: 2026-12-25T19:30:15
updated: 2026-12-25T19:30:15
version: 2
uses: 0
successes: 0
tags: web, research, links, extraction
---

## Steps
1. Use 'web_read' or 'browser_open' to fetch the page content.
2. Identify all <a> tags and their 'href' attributes.
3. Filter for internal and external links.
4. List the links for the user.

