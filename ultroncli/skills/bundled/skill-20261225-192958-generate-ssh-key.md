---
id: skill-20261225-192958-generate-ssh-key
name: Generate SSH Key
description: Generate a new SSH key pair for secure remote access.
trigger: create ssh key, generate public key, setup ssh, new ssh pair
created: 2026-12-25T19:29:58
updated: 2026-12-25T19:29:58
version: 2
uses: 0
successes: 0
tags: security, dev, ssh, access
---

## Steps
1. Run 'ssh-keygen' via 'shell'.
2. Ask user for the key name and passphrase.
3. Save the keys to the standard '.ssh' directory.
4. Display the public key to the user.

