# Memory system (implemented foundation)

`ultron.memory.MemoryStore(path)` creates a local SQLite database and supports `add`, `approve`, `search`, `get`, `delete`, and `clear`. Search defaults to approved records only. FTS5 is used where the SQLite build supports it; a simple LIKE fallback keeps the store usable with reduced SQLite builds. Each record stores text, source, JSON metadata, approval state, a deduplication hash, and a UTC timestamp.

Saving a note is not training. The store does not change model weights, embed documents, parse PDFs/Office formats, or automatically ingest conversation history. Call `add(..., approved=True)` only when the user has deliberately approved retaining that information; otherwise call `approve(id)` after review. Search results preserve source metadata for attribution. A future UI needs user-facing retention and consent controls before automatic collection is added.
