---
id: skill-20261225-192951-manage-user-accounts
name: Manage User Accounts
description: List, add, or remove local Windows user accounts.
trigger: add user, remove user account, list users, manage accounts
created: 2026-12-25T19:29:51
updated: 2026-12-25T19:29:51
version: 2
uses: 0
successes: 0
tags: system, security, users, windows
---

## Steps
1. List all local users using 'net user'.
2. Ask user for the action (add/remove/list).
3. Run the appropriate 'net user' command with elevation.

