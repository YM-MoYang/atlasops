# Changelog

All notable changes to AtlasOps are documented in this file.

## [Unreleased]

### Added

- Automatic `.env` loading (`atlasops.config`) guarded for pytest isolation.
- Process-wide runtime caches (`atlasops.runtime` & `atlasops.db.session`) for `EmbeddingProvider`, `RerankerProvider`, shared local/remote `QdrantClient`, and SQLite-safe SQLAlchemy `Engine` with `PRAGMA foreign_keys=ON`.
- Idempotent seed corpus bootstrap CLI (`python -m atlasops.bootstrap`) for zero-external-service local SQLite + local file Qdrant startup.
- Multi-turn `history` support and `Conversation + MultiHop` default retrieval mode on `/api/v1/qa/answer` and `/api/v1/qa/stream` (configurable via `ATLASOPS_QA_RETRIEVER`), exposing `resolved_query`, `resolution`, and `routes`.
- Live SSE streaming (`trace` / `token` / `answer` / `done`) and multi-turn conversation history in the Web UI (`src/atlasops/static/app.js`).
- DeepSeek official OpenAI-compatible defaults (`https://api.deepseek.com/v1`, `deepseek-chat`), `response_format={"type": "json_object"}`, `<think>` block stripping, and cross-script CJK/Latin citation validation support.
- 7 new automated tests covering multi-turn SSE QA, DeepSeek generation adapter, cross-script citation validation, `.env` loader, runtime caches, and idempotent bootstrap (`117 passed`).

## [1.0.0] - 2026-12-27

### Added

- Multi-tenant document ingestion with Markdown, TXT and text-layer PDF parsing.
- SHA-256 deduplication, content-addressed object storage and retryable ingestion jobs.
- SQLAlchemy data model, Alembic migrations and database constraints for tenant isolation.
- Qdrant Dense indexing with current-revision replacement and deletion.
- BM25 sparse retrieval, weighted RRF Hybrid retrieval and Cross-Encoder reranking.
- Real local models: `BAAI/bge-m3` and `BAAI/bge-reranker-base` on CUDA.
- Deterministic multi-hop query planning, multi-route retrieval and evidence grouping.
- Multi-turn pronoun/ellipsis query resolution without an Agent loop.
- Evidence-only grounding, exact citation quote/span validation and fail-closed refusal.
- SSE question answering with retrieval, evidence, generation and validation Trace events.
- Local-first web UI: chat, evidence sidebar, citation jump, upload and job recovery.
- Tenant-admin lifecycle API for deletion and historical revision activation.
- Prompt-injection boundary hardening with XML-escaped untrusted evidence.
- Locked 100-question core benchmark, 20-question multi-turn/conflict suite and 30-question extension.
- Unified 150-question final evaluation with retrieval, evidence, refusal, leakage, latency and cost metrics.
- Architecture SVG, final evaluation report, data card and per-file project walkthrough.

### Verified

- 110 automated tests passing.
- Ruff static checks passing.
- JavaScript syntax checks passing.
- 150-question real-model final mode:
  - Recall@5 `0.9244`
  - nDCG@5 `0.9287`
  - MRR `0.9538`
  - Full evidence coverage `0.8908`
  - No-answer refusal `1.000`
  - Permission refusal `1.000`
  - Forbidden leak `0`, stale-revision leak `0`
- External API cost `$0`; local retrieval p50 `52.96 ms`, p95 `205.52 ms`.

### Boundaries

- Synthetic enterprise corpus, not a general-domain benchmark.
- Extractive generation is the default; a real streaming generation LLM is not included.
- PostgreSQL and Qdrant Server production deployment requires further load testing.
- OCR, multi-Agent autonomy, tool loops and external write-back are intentionally excluded.
