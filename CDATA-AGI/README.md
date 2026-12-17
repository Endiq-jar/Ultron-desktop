# CDATA-AGI local memory storage

ULTRONLLM creates its local, offline-first persistent memory database here as `memory.sqlite3` (with SQLite WAL sidecar files when enabled). The database is generated on first app startup and is intentionally excluded from Git. This folder contains the memory database only; application code remains in `ultron/memory/`.

Records are available to retrieval only after explicit user approval. Do not copy personal histories, credentials, or a live database into source control. Back up this database if you need to preserve saved memories across reinstallations.
