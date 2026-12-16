# Changelog

## ULTRONLLM transformation — foundation milestone (in progress)

- Rebranded visible application identity to ULTRONLLM while preserving the `ultron` Python package and historical local data paths.
- Added a bounded agent orchestration library with explicit agent tool allowlists, independent permission callbacks, cancellation signaling, checkpoints, task budgets, and bounded lazy background workers.
- Added a local SQLite memory store with approval-gated retrieval, source metadata, deduplication, user deletion, FTS5 and fallback search.
- Added a metadata-first package catalog with manifest validation, dependency checks, explicit grants, deactivation/uninstall, and trusted-handler-only dispatch. No package code is dynamically imported or executed.
- Added repository ignores and removed runtime config/history/log/cache artifacts from version control's index without deleting the local runtime files.
- Fixed the hard-coded developer filesystem path in `run.bat` and corrected its initialization typo.

The complete provider registry, UI integration/redesign, browser research, embeddings, isolated generated-package execution, PowerShell maintenance scripts, and other items in the master mission remain unfinished. This is not a claim of feature-complete delivery.
