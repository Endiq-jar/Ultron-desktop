---
id: skill-20261225-192744-send-email-smtp
name: Send Email SMTP
description: Send an email using SMTP (requires user-provided credentials).
trigger: send email, email via python, automate email sending
created: 2026-12-25T19:27:44
updated: 2026-12-25T19:27:44
version: 2
uses: 0
successes: 0
tags: email, automation, smtp, communication
---

## Steps
1. Ask user for SMTP server, port, email, and password (securely).
2. Ask for recipient, subject, and body.
3. Use 'code_run' with 'smtplib' to send the email.
4. Confirm success or report errors.

