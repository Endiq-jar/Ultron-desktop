---
id: skill-20261225-192730-scrape-web-data
name: Scrape Web Data
description: Scrape product prices or specific data from a list of URLs.
trigger: scrape prices, get data from website, track prices, web scraping
created: 2026-12-25T19:27:30
updated: 2026-12-25T19:27:30
version: 2
uses: 0
successes: 0
tags: scraping, web, data, research
---

## Steps
1. Read the list of URLs from a file or user input.
2. For each URL, use 'web_read' or 'browser_open' to fetch content.
3. Extract the target data (e.g., price) using CSS selectors or text patterns.
4. Save the results to a CSV file in 'UData/research/'.

