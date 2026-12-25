---
id: skill-20261225-192737-bulk-resize-images
name: Bulk Resize Images
description: Resize a batch of images to a specific width/height or percentage.
trigger: resize images, bulk resize, make images smaller, change image size
created: 2026-12-25T19:27:37
updated: 2026-12-25T19:27:37
version: 2
uses: 0
successes: 0
tags: images, resize, batch, media
---

## Steps
1. Ask user for the target dimensions or scale.
2. Use 'code_run' with 'Pillow' to resize all images in a folder.
3. Save resized images to a 'resized' subfolder.
4. Report the number of processed images.

