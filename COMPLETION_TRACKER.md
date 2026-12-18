# Repository Completion Tracker

**Branch:** `arena/8a49d9d8-ultron-desktop`
**Audit state:** Windows UI/test/build validation complete; interactive Task Scheduler and browser-runtime verification pending
**Last verified:** 2026-12-16 (UTC)

This tracker records repository-backed work only. “Complete” means implemented and exercised by an available test/check; platform-only behaviour remains unverified until run on its target OS. No secret values or runtime user data are recorded here.

## Counts

- **Identified tasks:** 30
- **Completed and verified:** 24
- **In progress:** 1
- **Remaining:** 4 (A14–A17: two are intentionally policy-limited and two lack a defined shipped user workflow)
- **Blocked by environment/platform:** 1 (A13: Playwright/browser runtime unavailable here)

## Work items

| ID | Area | Status | Evidence / next step |
|---|---|---|---|
| A01 | Inspect project structure, source, config, dependencies, tests, and history | Complete | Repository inventory, test/workflow/dependency review, Git status, and available commit history inspected. The clone exposes only one grafted baseline commit; deeper history is unavailable. |
| A02 | Preserve existing user/runtime files and branch state | Complete | Work remains on the supplied branch. Local runtime config/history/log files were preserved; they are removed from the proposed Git index to keep private state out of future commits. |
| A03 | Web research and source extraction | Complete | Intent-triggered search/read, redirect/public-host checks, bounds, source attribution, and untrusted-content guidance; covered by web-research tests. |
| A04 | Planning and self-review guidance | Complete | Complex-task answer guidance in `ultron/brain.py`; brain tests cover context/guidance. |
| A05 | Approved-memory retrieval | Complete | `MemoryStore` is connected to chat and searches only approved notes when asked; store/brain tests pass. |
| A06 | Bounded agent coordination | Complete | Validated SAFE action sequences use `AgentOrchestrator` with step/call/time limits and discovered specialist roles; sensitive actions remain individual approval cards. |
| A07 | Desktop utilities and permission checks | Complete | Existing utility/action catalog retained; screenshot, screen OCR, and clipboard read enforce consent. |
| A08 | Public rendered DOM access | Complete | Optional Playwright in an ephemeral context; reads, follows public links, and toggles native non-form disclosures after approval. No profile, forms, downloads, or submit controls. Unit tests cover destination/request policy. |
| A09 | Reminders, public-page watches, and notices | Complete | SQLite-backed and approval-gated; Windows fixed Task Scheduler handlers are limited to reminder display or public-page checks; non-Windows/unavailable scheduler falls back to in-app polling. Mocked schedule/delivery tests pass. |
| A10 | Windows-specific execution validation | Complete | GitHub Actions ran the full test suite, including Tk and AVIF attachment tests, and built portable Windows x86 and x64 bundles successfully (latest validation run `50234988939`). Live Task Scheduler notification behavior still has not been exercised interactively. |
| A11 | UI smoke / Tk-dependent test suite | Complete | Added a real animated-GIF gallery integration test and enabled the complete pytest suite on Windows runners with Tk. All tests passed on Windows x86 and x64 in GitHub Actions run `50234988939`; Linux validation still skips Tk-only tests because this sandbox has no `tkinter` or display. |
| A12 | Optional capability setup instructions | Complete | Optional Tesseract/Playwright/PDF/transcript dependencies and limitations documented; local Tesseract/browser binaries remain user-installed. |
| A13 | Desktop browser execution capability | Blocked | Live page rendering requires optional Playwright plus a local Chrome/Edge/Chromium binary; neither Playwright nor a supported browser binary is available in this sandbox, and browser downloads are outside the permitted network hosts. The path's mocked policy tests still pass. |
| A14 | Full browser interactions (authentication/forms/submission) | Remaining by policy | Intentionally unsupported: this would permit account, purchase, and other high-impact side effects. Do not remove consent/security boundaries. |
| A15 | Agent framework as general autonomous multi-agent planner | Remaining | Safe action-sequence coordination is integrated; a general autonomous multi-agent planner is not part of the current bounded chat runtime. |
| A16 | Knowledge graph / persistent goals / feedback learning | Remaining | Not clearly required by shipped workflows; README identifies these as absent rather than claiming implementation. Do not add unrelated learning or background profiling. |
| A17 | Task Scheduler arbitrary commands | Remaining by policy | Only fixed reminder and read-only public-page check tasks are supported; user-authored scheduled commands remain blocked. |
| A18 | API key/secret audit | Complete | Reviewed config/credential changes and scanned tracked/untracked source and documentation for common provider-key shapes without printing values. Findings were test fixtures or credential-handling code; no live key-shaped secret was identified. Local runtime files were removed from the proposed index without staging their contents. |
| A19 | Runtime-data Git hygiene | Complete | `.gitignore` excludes `data/`, databases, secrets, build outputs, and Python bytecode. Baseline-tracked local config/history/log files and generated bytecode have been removed from the proposed Git index only; local copies are still present. |
| A20 | Repository-wide source/test/config audit | Complete | Audited repository inventory, source/config/dependency/test/workflow/docs surfaces, action/security subprocess paths, secret-pattern hygiene, and available tests. Known platform limitations and unimplemented/policy-scoped capabilities are itemized above rather than described as done. |
| A21 | Available headless tests | Complete | Latest Linux-compatible selected run: 204 passed locally. The complete test suite, including Tk/UI and AVIF attachment tests, passed on Windows x86 and x64 in GitHub Actions run `50234988939`. |
| A22 | Lint, Bandit, compilation, whitespace checks | Complete | Ruff/Bandit on workflow-selected modules, `compileall`, and CRLF-aware `git diff --check` passed. |
| A23 | Build/package validation | Complete | GitHub Actions built and uploaded the Windows x86 and x64 portable packages successfully after the full Windows test suite (run `50234988939`). |
| A24 | Review/stage/commit | Complete | Committed the local implementation as `90bf167`, merged the concurrently advanced remote branch as `6ca6841`, and pushed the current branch. Local runtime files remain preserved; the supplied UI concept image is explicitly labeled as a mockup and included. |
| A25 | Tagged specialist-agent discovery and tool health check | Complete | Added domain-tagged specialist profiles that are registered only when real tools exist; connected the chat SAFE-sequence coordinator to specialist selection. `ToolHealthChecker` inspects registrations without invoking handlers. Agent tests and selected lint/security checks pass; latest GitHub Actions run succeeded. |
| A26 | Bounded ZIP archive creation and extraction | Complete | Added confirmation-gated ZIP helpers and exposed `create_zip_archive` / `extract_zip_archive` as ULTRON chat approval cards. Sensitive-path and symlink rejection, traversal/special-file/duplicate-name checks, Windows-safe paths, 2,000-entry and 512 MiB bounds, compression-ratio limits, exclusive no-overwrite publication, and extraction rollback are covered by 15 archive/action integration tests. |
| A27 | Rich code and image attachment rendering | In progress | Added language detection, lexical highlighting, numbered/selectable/foldable code panels with copy/save/static-validate/wrap controls, plus a local-only Pillow gallery. Conversation history stores bounded local image path references (never image bytes) and can restore previews when the original file remains available; references with detected secret patterns or unsafe/unavailable targets are not previewed. The decoder enforces a 24-million-pixel cap, caps animations at 500 frames and playback delays at 10 seconds, and the gallery supports GIF playback and manual frame stepping. When Pillow's AVIF codec is available, AVIF attachments decode under these limits and convert to PNG for model compatibility; the file picker now includes AVIF. Tests cover history/path safety, image bounds, AVIF normalization, frame selection/duration/count bounds, and play/pause/step/close interactions; Windows CI runs UI tests with Tk on x86 and x64. Remaining: durable media copies/import-export, image crop/annotation/comparison/drag-drop, broader language/format/IDE support, and math/video/diagram/interactive/specialized renderers. Generated-code execution remains deliberately disabled without OS-level sandboxing. || A28 | Ordered hybrid cloud provider routing and account-model failover | Complete | Hybrid order is Gemini → Groq → OpenRouter → Arena.ai, followed by optional Ollama. Gemini and OpenRouter full account catalogs are distinguished from free-only picker caches; model-level retries include recoverable billing/quota/unavailable errors, and streaming failover stops after partial output to prevent mixed answers. Updated UI/help/security documentation and added route, model-catalog, retry, and streaming tests. |
| A29 | Harden user-supplied Office XML parsing | Complete | Replaced direct stdlib XML parsing in DOCX/XLSX/PPTX text extraction with `defusedxml`, rejects DTD/entity declarations, and caps each expanded archive XML member at 4 MiB. Adversarial DTD/entity and oversized-member tests pass; ZIP extraction safeguards remain unchanged. |
| A30 | Audit pinned dependency ranges for known vulnerabilities | Complete | `pip-audit` initially found 42 Pillow advisories against the old optional `Pillow 12.3` range. Raised the optional requirement floor to Pillow 13.0.0; rerun across core, optional, and dev requirements reported no known vulnerabilities. Confirmed Pillow 13 binary wheels are available for Windows x86/x64 on Python 3.11/3.14. |

## Latest validation

- Windows app launch error fix: Microsoft Edge resolves its executable from PATH or standard install locations before launching without a shell; allowlisted apps lacking a launcher now return a clear message rather than raising `KeyError`. Task Manager `WinError 740` now explains that Windows requires elevation and ULTRON will not auto-elevate or bypass that OS boundary. Action/startup tests passed (**14 passed**), with Ruff, compileall, and whitespace checks clean.
- Stuck-chat regression fix: the UI queue pump now isolates callback failures, continues servicing queued events, safely reschedules after Tk teardown, and releases chat controls with a recovery message if a terminal event cannot refresh a stale widget. Provider notices now show which cloud provider ULTRON is contacting and are visible in the pending response bubble. Added a queue-pump regression test and hybrid routing notice assertions.
- Current validation: **204 passed, 1 skipped** in the Linux-compatible selected suite; `tests/test_brain.py` passed (**11 passed**); Ruff, compileall, and `git diff --check` passed. GitHub Actions run `50237380622` passed the complete Tk-enabled test suite and portable builds on Windows x86 and x64, including the new queue-pump recovery regression. Only the existing Node.js 20 action deprecation warning was reported. Tk-dependent tests cannot be collected locally because this environment has no Tkinter.
- Latest full selected headless run: **204 passed, 1 skipped** locally (includes routing, restored-image-reference, bounded-image decode, hostile Office XML, animated-image, and AVIF normalization tests); the Tk integration module skips locally because Tkinter is unavailable.
- Pillow 13.0.0 AVIF normalization test passed locally: the bounded decoded image is converted to PNG before multimodal upload, and the local AVIF path is accepted for gallery history previews. Platforms without Pillow AVIF codec support skip the codec-specific test.
- GitHub Actions run `50234988939` for `082a885`: the complete pytest suite passed on Windows x86 and x64 with Pillow/Tk enabled, and both portable builds succeeded. This includes the AVIF attachment test and the animated image-gallery play/pause/frame-step/close integration test. Only the existing Node.js 20 action deprecation warning was reported.
- Animation checks passed on Pillow 13.0.0: requested GIF frame decoding, clamped 30-second frame delay, 500-frame cap, and out-of-range frame rejection. Windows Tk integration verifies play/pause, frame stepping, and close behavior on both x86 and x64. Ruff, compileall, and whitespace checks passed.
- GitHub Actions run `50223531926` for `a9046a5`: quality/headless tests plus Windows x86/x64 tests and portable builds all passed; only the existing Node.js 20 action deprecation warning was reported.
- GitHub Actions run `50105131913` for commit `6bcc2eb`: quality/headless tests and Windows x86/x64 tests plus portable builds all passed. The run reported only the existing Node.js 20 action deprecation warning. Earlier Windows runs exposed a JSON-escaped backslash assertion in the new path-reference test; the assertion now compares parsed JSON values and passed on both Windows architectures.
- `pip-audit -r requirements.txt -r requirements-optional.txt -r requirements-dev.txt`: **no known vulnerabilities** after raising the optional Pillow minimum to 13.0.0. Before the fix, the old Pillow range resolved to 12.3.0 and produced 42 advisories.
- `bandit -r ultron -ll`: no issues identified after hardened OOXML parsing and documenting low-confidence `B604` false positives at consent-aware interpreter selector calls. The target XML/file-I/O audit is clean.
- Earlier renderer validation: `pytest` **187 passed** in the broad headless-compatible selection locally (including 15 ZIP and 4 code-rendering tests).
- GitHub Actions run `50099424787` for commit `c0921cb`: quality/headless tests and Windows x86/x64 test/build/package jobs passed for the chat renderer changes. The workflow emitted a non-failing Node.js 20 action deprecation warning.
- The seven listed UI/legacy test modules remain excluded only from the Linux headless job because Tk is unavailable there; all are collected by the complete Windows test-suite job.
- `ruff`: passed on `ultron/code_rendering.py`, `ultron/markdown_renderer.py`, `ultron/image_viewer.py`, and new code-rendering tests. The app check passed with pre-existing `BLE001`, `RUF100`, `SIM102`, and `S110` findings ignored.
- `bandit`: passed on the code-rendering and image-viewer modules; XML validation explicitly rejects DOCTYPE/external entities.
- `python -m compileall -q main.py ultron tests`: passed.
- `git -c core.whitespace=cr-at-eol diff --check`: passed.
- Interactive Task Scheduler notification delivery, Tesseract OCR, and live Playwright browser rendering were not verified in this environment. Windows UI smoke tests were run in GitHub Actions; browser rendering remains blocked by the missing supported local browser binary.

## Known issues and next priorities

1. Live Task Scheduler notification behavior still needs interactive verification on a Windows desktop; the automated Windows/Tk UI suite is now passing on x86 and x64.
2. Live browser DOM rendering remains unverified because Playwright and a supported local browser binary are unavailable here.
3. General autonomous multi-agent planning, standalone knowledge graphs/persistent goals/feedback learning, authenticated browser/form submission, and arbitrary scheduled commands are not implemented. High-impact browser and scheduling behavior remains intentionally blocked; richer planning/memory features need a concrete user workflow and explicit retention/approval design.
4. Provider registry and package catalog remain metadata/library foundations; do not claim they are fully integrated into ordinary chat or safe for untrusted generated code.

## Safety and scope invariants

- A model proposal never independently authorizes a sensitive action.
- Clipboard access, screen capture/OCR, reminders, page watches, DOM link/disclosure operations, downloads, and shell actions retain their approval/security gates as defined by their specific policy.
- “Full Consent Mode” is not unrestricted access. Fixed Task Scheduler jobs run only trusted ULTRON entrypoints with random local IDs; arbitrary user/model shell commands are not scheduled.
- External webpage text is untrusted data. Local/private network destinations, browser profiles, authentication, form entry, and transaction submission are not enabled.
- API keys, local history, configs, logs, and generated runtime databases must not be staged or committed.
