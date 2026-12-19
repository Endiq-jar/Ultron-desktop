# Skills reference

Skills are the procedural memory of UltronCLI. See `learning.md` for how
they are created; this page documents the file contract and the tools.

## File contract

- Location: `UData/skills/<id>.md`
- Encoding: UTF-8
- Frontmatter keys: `id, name, description, trigger, created, updated,
  version, uses, successes, tags`
- Body: `## Steps` (numbered), optional `## Origin`, `## Notes`

## Tools exposed to the model

| Tool | Purpose |
|------|---------|
| `skill_save` | Persist a new skill (name, description, steps, trigger, tags) |
| `skill_use` | Load a skill by id, follow it, bump `uses` |
| `skill_list` | Compact index of all skills |

## CLI

```bash
ultroncli skills list
ultroncli skills show  skill-20261219-101530-clean-temp
ultroncli skills forget skill-20261219-101530-clean-temp
```

## UI

Sidebar → **Skills** shows every learned skill with version, usage
count and full steps.

## Good skill hygiene (what the learner enforces)

- Imperative names: "Clean Windows temp junk", not "Temp files".
- One-line description including *when* to use it.
- 3-20 concrete steps, no conversational filler.
- Triggers: phrases a user would actually type.
- Max 2 new skills per reflection; similar skills get improved, not
  duplicated.
