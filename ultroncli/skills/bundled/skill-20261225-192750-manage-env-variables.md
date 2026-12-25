---
id: skill-20261225-192750-manage-env-variables
name: Manage Env Variables
description: Add, edit, or delete system and user environment variables.
trigger: set env variable, add to path, change environment variables
created: 2026-12-25T19:27:50
updated: 2026-12-25T19:27:50
version: 2
uses: 0
successes: 0
tags: system, configuration, environment, variables
---

## Steps
1. List current environment variables using 'pc_powershell'.
2. Ask user for the variable name and the action (add/edit/delete).
3. Apply the change using 'pc_powershell'.
4. Inform the user that a restart may be required for some apps.

