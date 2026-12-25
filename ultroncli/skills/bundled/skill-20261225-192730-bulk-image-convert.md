---
id: skill-20261225-192730-bulk-image-convert
name: Bulk Image Convert
description: Convert a folder of images from one format to another (e.g., PNG to JPG).
trigger: convert images, png to jpg, bulk image conversion, change image format
created: 2026-12-25T19:27:30
updated: 2026-12-25T19:27:30
version: 2
uses: 0
successes: 0
tags: images, conversion, batch, media
---

## Steps
1. Identify image files in the source directory.
2. Use 'code_run' with the 'Pillow' library to process images.
3. Save converted images to a new folder in 'UData/cache/'.
4. Report the number of successfully converted files.

