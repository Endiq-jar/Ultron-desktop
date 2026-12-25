---
id: skill-20261225-193005-generate-qr-code
name: Generate QR Code
description: Generate a QR code for a given URL or text.
trigger: create qr code, make a qr, generate qr for url
created: 2026-12-25T19:30:05
updated: 2026-12-25T19:30:05
version: 2
uses: 0
successes: 0
tags: utility, qr, generation, media
---

## Steps
1. Ask user for the content (URL/text).
2. Use 'code_run' with the 'qrcode' library to generate the image.
3. Save the QR code to 'UData/research/'.
4. Display the image to the user.

