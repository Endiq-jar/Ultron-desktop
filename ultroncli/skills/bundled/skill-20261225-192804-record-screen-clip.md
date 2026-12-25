---
id: skill-20261225-192804-record-screen-clip
name: Record Screen Clip
description: Record a short screen clip (requires specific tools like ffmpeg).
trigger: record screen, screen capture video, record a clip, screen recording
created: 2026-12-25T19:28:04
updated: 2026-12-25T19:28:04
version: 2
uses: 0
successes: 0
tags: video, screen, record, media
---

## Steps
1. Check for 'ffmpeg' with screen capture support.
2. Ask user for the recording duration and region.
3. Run the capture command via 'shell'.
4. Save the video to 'UData/cache/'.

