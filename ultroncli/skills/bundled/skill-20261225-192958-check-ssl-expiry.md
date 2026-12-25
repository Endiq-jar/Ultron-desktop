---
id: skill-20261225-192958-check-ssl-expiry
name: Check SSL Expiry
description: Check the expiration date and validity of an SSL certificate for a URL.
trigger: check ssl, when does certificate expire, ssl validity, website security check
created: 2026-12-25T19:29:58
updated: 2026-12-25T19:29:58
version: 2
uses: 0
successes: 0
tags: web, security, ssl, monitoring
---

## Steps
1. Use 'code_run' with 'ssl' and 'socket' to fetch the certificate.
2. Extract the 'notAfter' date.
3. Calculate days remaining and alert the user if it's expiring soon.

