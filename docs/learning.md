# Self-learning loop

UltronCLI grows with use. Three mechanisms, all stored in `UData/`:

## 1. Skills (procedures)

`UData/skills/*.md` - markdown with frontmatter:

```
---
id: skill-20261219-101530-clean-temp
name: Clean Windows temp junk
description: Remove temp files safely on Windows...
trigger: slow pc, free disk space, junk files
created: 2026-12-19T10:15:30
updated: 2026-12-19T10:15:30
version: 1
uses: 0
successes: 0
tags: system, windows
---

## Steps
1. Run system_diagnose and show the user the junk candidates.
2. Run system_clean with apply=false...
```

- **Created** by `learner.reflect()` after tasks (or directly via the
  `skill_save` tool).
- **Improved during use**: if a new skill is similar to an existing one
  (token overlap >= 0.5), the learner bumps `version`, merges triggers
  and appends new steps instead of duplicating.
- **Used** via `skill_use` - loads the steps and bumps counters.
- The top skills (by recency) are indexed into every system prompt.

## 2. Memory (facts)

`UData/memory/facts.jsonl` - one JSON fact per line:

```json
{"text": "user's project dir: C:\\dev\\acme", "ts": "2026-12-19T10:15:30",
 "source": "chat-20261219-101530-ab12", "tags": "path"}
```

- Written by the `memory_save` tool or reflection.
- The newest ~25 de-duplicated facts are injected into the system prompt.
- `memory_search` does keyword-AND search at any time.

## 3. Nudges (persistence instinct)

- **Static**: the persona always reminds the model about the learning
  loop and the UData layout.
- **Mid-run**: after 3+ tool iterations with zero `skill_save`/
  `memory_save`/`skill_use` calls, a `system` nudge message is injected
  once per run (emitted to the UI as a `nudge` event).

## Reflection format

The learner asks the provider for strict JSON:

```json
{"skills": [{"name": "...", "description": "...", "steps": ["..."]}],
 "facts": ["..."], "summary": "..."}
```

Max 2 skills / 3 facts per reflection - quality over quantity. Failures
are logged to `UData/logs/learning.log` and never break the chat.

## Tuning

In `UData/config.json` (or the repo `configs/ultroncli/config.toml`):

```toml
[learning]
enabled = true       # master switch
reflect = true       # post-task reflection
nudge = true         # mid-run persistence reminder
max_skills_in_prompt = 40
max_facts_in_prompt = 25
```
