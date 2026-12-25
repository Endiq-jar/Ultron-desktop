---
id: skill-20261225-192743-update-python-packages
name: Update Python Packages
description: Update all installed Python packages to their latest versions using pip.
trigger: update python packages, upgrade pip packages, update all libraries
created: 2026-12-25T19:27:43
updated: 2026-12-25T19:27:43
version: 2
uses: 0
successes: 0
tags: python, maintenance, pip, update
---

## Steps
1. Run 'shell command="pip list --outdated"'.
2. Parse the list of outdated packages.
3. Run 'shell command="pip install --upgrade [package]"' for each.
4. Verify the updates.

