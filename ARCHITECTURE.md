# Architecture (current milestone)

## Compatibility boundary

`main.py` launches `ultron.app`; the `ultron` package name and existing settings/history formats remain unchanged. Existing provider clients, command/action modules, Tkinter screens, and the configuration migration path remain in place. `APP_NAME` controls visible product identity; historical action syntax and Python import paths remain compatible. Source runs keep repo-local `data/`; the shipped frozen bundles include `portable.flag` and store mutable data beside the executable. Frozen builds without that marker place mutable data in `%LOCALAPPDATA%\ULTRONLLM` and use `ultron.runtime.migrate_legacy_data` to copy legacy config, conversation history, and restricted fallback credentials only when target files are absent.

## Current modules

- `ultron.brain` coordinates the existing provider clients and routing. `ultron.providers` adds an adapter-injected metadata registry with discovery, health and cost-policy primitives, but it is not yet wired to these clients or the brain.
- `ultron.security`, `ultron.actions`, `ultron.consent_actions`, and `ultron.command_router` define host-action policy and execution. Do not replace their authorization path with model output.
- `ultron.core.modes` defines eight immutable execution profiles. `ultron.agents.orchestrator` runs caller-supplied steps through registered in-process agents and enforces step, tool-call, wall-clock, and queued-work limits. `ultron.agents.specialists` discovers role profiles only from tagged, registered tools; the chat's validated SAFE action sequence selects those profiles. Tool use must pass its permission check; cancellation is cooperative for handlers. This is not an autonomous multi-agent planner.
- `ultron.memory.store` persists user-approved retrievable notes in SQLite at `CDATA-AGI/memory.sqlite3` by default. FTS5 is preferred; a basic LIKE search is the fallback. The Tkinter Memory Center supports manual save/approval/search/deletion; when the user asks about remembered context, `ultron.brain` searches only approved notes and can include matching excerpts in provider context after showing a notice.
- `ultron.packages.manager` stores validated package manifests and consent state. It deliberately never imports entrypoints. Only trusted handlers registered by application code can run.
- `ultron.app` remains the legacy monolithic Tkinter implementation; extracting a full modular UI is still future work.

## Data flow and safety

Provider responses and external content are untrusted. Proposed actions must go through the existing proposal parser, policy checks, and consent interface. Agent tools are allowlisted by agent and rechecked at invocation. Package calls require activation and a registered trusted handler. Memory search returns approved records only. None of these layers infer user consent from a model response.

## Resource limits

The agent pool is lazy, has a configurable bounded worker/queue size, and does not spin when idle. SQLite uses a busy timeout and WAL. Current UI rendering, provider context sizing, and system resource scheduling retain existing implementations; end-to-end low-end Windows benchmarking has not yet been performed.

## Not implemented yet

Integration status is mixed: memory retrieval, bounded SAFE action-sequence coordination, public-page research/DOM reading, and reminders/watches are connected to existing chat or UI paths as described above. The provider registry and package catalog remain foundations outside the normal chat flow; thinking profiles are separate from the chat's bounded planning guidance. Dynamic model health/cost failover, semantic embeddings, package sandboxing, unrestricted browser automation, external communication connectors, and a large multi-screen redesign remain future work. Public-page browser access is read-only and does not authenticate, fill forms, or submit transactions.

## Prioritized transformation plan

1. **Preserve and secure the baseline:** keep `ultron.*` imports and the local data path, exclude runtime state from Git, retain secret migration, and keep existing consent tests green. (Initial repository hygiene and identity migration are underway.)
2. **Unify capabilities:** map the existing Windows/file/coding actions into a central registry without weakening their existing policy; expose the new agent foundation through bounded task state and progress.
3. **Provider orchestration:** retain the three existing clients and Claude route, introduce provider/model metadata and cancellation/retry/health behavior only after verifying real API IDs and compatibility. Explicitly keep paid routing opt-in.
4. **Integrate memory and packages:** expose user-controlled memory, source attribution, deletion, reviewed package metadata, and trusted capability activation. Build a true process/OS sandbox before any generated source can run.
5. **Research and communication:** add source-verified retrieval and narrow explicit-consent connectors; treat all external page/message content as untrusted.
6. **Modularize and redesign UI:** extract one working screen at a time, wire each control to real services, and keep a runnable Tkinter app while incrementally replacing the legacy monolith.
7. **Windows reliability and release:** add the requested maintenance scripts, run Windows 10/11 and 32/64-bit validation, full Tk UI tests, dependency/security scans, then prepare the branch and PR.
