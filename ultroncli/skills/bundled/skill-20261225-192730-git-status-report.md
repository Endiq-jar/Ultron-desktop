---
id: skill-20261225-192730-git-status-report
name: Git Status Report
description: Generate a summary report of recent Git commits and changes.
trigger: git summary, what did i do this week, git log report, project status
created: 2026-12-25T19:27:30
updated: 2026-12-25T19:27:30
version: 2
uses: 0
successes: 0
tags: git, report, development, status
---

## Steps
1. Navigate to the project directory.
2. Run 'shell command="git log --since=1.week --oneline"'.
3. Run 'shell command="git diff --stat"'.
4. Format the output into a readable report in 'UData/research/'.

