# Project instructions

- Keep OCR, extraction, validation, storage and HTTP concerns separate.
- Prefer deterministic processing; never require an external model or paid API.
- Treat uploads and OCR text as untrusted. Do not log invoice contents.
- Confidence is heuristic, not a probability. Preserve extraction evidence on review.
- Run pytest after changes; add Alembic migrations for schema changes.
- Keep PROGRESS.md concise and current.
