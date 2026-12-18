-- Runs once on first container start (empty data directory).
-- Alembic migration 0001 also creates the extension, so a database restored
-- from a dump without this init script still converges. Both are idempotent.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;   -- keyword/fuzzy search, used from Phase 5
