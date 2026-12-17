# Memory system (implemented foundation)

The default database is `CDATA-AGI/memory.sqlite3` at the repository/application root. For an isolated app/test data directory, the same `CDATA-AGI/memory.sqlite3` layout is created beneath that supplied directory. SQLite and WAL sidecars are Git-ignored; `CDATA-AGI/README.md` describes local storage.

`ultron.memory.MemoryStore(path)` creates a local SQLite database and supports `add`, `approve`, `search`, `get`, `list_records`, `delete`, and `clear`. The Tkinter Memory Center exposes note creation, search, detail/source inspection, approval/revocation, and deletion. Search defaults to approved records only. FTS5 is used where the SQLite build supports it; a simple LIKE fallback keeps the store usable with reduced SQLite builds. Each record stores text, source, JSON metadata, approval state, a deduplication hash, and a UTC timestamp.

Saving a note is not training. The store does not change model weights, embed documents, parse PDFs/Office formats, or automatically ingest conversation history. Call `add(..., approved=True)` only when the user has deliberately approved retaining that information; otherwise call `approve(id)` after review. Search results preserve source metadata for attribution. A future UI needs user-facing retention and consent controls before automatic collection is added.
