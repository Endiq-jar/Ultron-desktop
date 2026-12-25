---
id: skill-20261225-192750-setup-local-web-server
name: Setup Local Web Server
description: Start a simple HTTP server in the current directory for testing.
trigger: start web server, local host, serve files, test website locally
created: 2026-12-25T19:27:50
updated: 2026-12-25T19:27:50
version: 2
uses: 0
successes: 0
tags: web, dev, server, testing
---

## Steps
1. Navigate to the target directory.
2. Run 'code_run' with 'python -m http.server [port]'.
3. Provide the local URL (e.g., http://localhost:8000) to the user.
4. Keep the server running until the user stops it.

