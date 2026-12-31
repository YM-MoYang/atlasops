# Changelog

All notable changes to AtlasOps are documented in this file.

## [2.0.0] - 2026-12-31

### Added

- ACL-filtered document and revision tree API (`GET /api/v1/documents`, `list_accessible_documents` in `src/atlasops/lifecycle.py`) ensuring zero metadata leakage across tenants or unauthorized ACL groups.
- Web UI Document Management & Compliance panel (`src/atlasops/static/documents.js`, `index.html`, `styles.css`): tenant-scoped document/revision list, historical revision rollback (`activate`), document deletion, on-demand DB-to-Qdrant reconciliation, and live tenant audit log viewer.
- Role selector (`employee` / `tenant_admin`) in the Web UI identity bar and identity-scoped persistent chat history (`localStorage` isolated per `tenant::user`).
- Real browser CDP E2E verification and live WebM recorder (`scripts/e2e_browser_verify.mjs`) executing 6 end-to-end assertions against live `uvicorn + SQLite + Qdrant + CUDA bge-m3/reranker + DeepSeek`.
- Replaced the simulated `v1.0.0` Canvas animation in `docs/demo.webm` with a genuine 1280×720 VP9 live recording (2,174 frames, 2.49 MB) captured during real E2E execution; updated `docs/demo-script.md` and added `docs/release-notes-v2.0.0.md`.

### Verified

- 140 automated tests passing (`pytest`), Ruff clean, all 3 frontend JS files (`app.js`, `upload.js`, `documents.js`) syntax-checked, and `uv lock --check` passing.
- 6 / 6 real live browser E2E checks passed (health, Chinese native streaming QA + `[S1]` citation highlight, Chinese multi-turn coreference, reload chat persistence, `Acme · Sales` ACL refusal, and Document Management reconcile + audit log).

## [1.3.0] - 2026-12-31

### Added

- Production HS256 Bearer JWT authentication (`ATLASOPS_AUTH_MODE=jwt|hybrid|dev_headers`) with token issuance/verification helpers in `src/atlasops/api/auth.py` and sliding-window per-user rate limiting in `src/atlasops/rate_limit.py`.
- Immutable tenant-scoped `audit_logs` database table (`src/atlasops/db/models.py`), Alembic migration `8c2a9f41e01b`, audit service (`src/atlasops/audit.py`), and tenant-admin query endpoint (`GET /api/v1/admin/audit-events`).
- Fingerprint-validated BM25 sparse index cache (`src/atlasops/sparse_cache.py`) eliminating per-request database rebuilds, with automatic invalidation on ingestion, deletion, activation, and reconciliation.
- DB-to-Qdrant index drift detection and repair (`src/atlasops/reconciliation.py`, CLI `python -m atlasops.reconciliation`, and admin endpoint `POST /api/v1/admin/reconcile`).
- Standalone persistent database-backed ingestion worker with stale-running crash recovery (`src/atlasops/worker.py`, `ATLASOPS_DISPATCHER_MODE=database`).
- Operational readiness probe (`GET /readyz`) and Prometheus text metrics endpoint (`GET /metrics`, `src/atlasops/metrics.py`).
- Multi-service production container manifests (`Dockerfile`, `.dockerignore`, `docker-compose.yml`), GitHub Actions CI pipeline (`.github/workflows/ci.yml`), production guide (`docs/production-deployment.md`), and `v1.3.0` release notes (`docs/release-notes-v1.3.0.md`).

### Verified

- 139 automated tests passing (`pytest`, including Alembic migration replay for `audit_logs`, JWT auth, rate limiter, BM25 cache, DB-Qdrant reconciliation, crash-recovering worker, `/readyz`, and `/metrics`).
- Ruff static checks, JavaScript syntax checks, and `uv lock --check` passing.

## [1.2.0] - 2026-12-31

### Added

- Public external benchmark loaders and evaluators (`src/atlasops/public_benchmark_loaders.py`, `src/atlasops/public_benchmarks.py`) with 1,000-resample Bootstrap 95% confidence intervals covering BEIR (`SciFact`, `NFCorpus`), HotpotQA (`distractor/validation`), CANARD (`test`), and external Wikipedia ALCE-style citation generation.
- Deterministic Chinese pronoun and elliptical follow-up resolution in `ConversationQueryResolver` (`src/atlasops/conversation.py`) alongside existing English support.
- Resilient streamed `<citations>` JSON recovery parser (`_parse_citations_json` in `src/atlasops/generation.py`) to handle unescaped quotes in markdown/table citations while keeping strict `CitationValidator` span enforcement.
- Offline unit tests for Chinese coreference, streamed citation recovery, and all public benchmark loaders/evaluators (`tests/test_public_benchmarks.py`, `tests/test_conversation.py`, `tests/test_generation.py`; `132 passed`).
- Public benchmark report (`docs/public-benchmarks.md`) and `v1.2.0` release notes (`docs/release-notes-v1.2.0.md`).

### Verified

- 132 automated tests passing (`pytest`), Ruff clean, JavaScript syntax clean.
- Zero-shot BEIR `SciFact` (5,183 docs, 300 queries): Hybrid + Rerank nDCG@10 `0.7220` (+8.05pp vs Dense `0.6415`), Recall@10 `0.8428`.
- Zero-shot BEIR `NFCorpus` (3,633 docs, 323 queries): Hybrid RRF nDCG@10 `0.3405`, Hybrid + Rerank MRR@10 `0.5682` (+5.59pp vs BM25).
- HotpotQA `distractor` (300 questions): Hybrid + Rerank Full Supporting Coverage `0.9100` (Comparison `1.0000`, Bridge `0.8911`); MultiHop `0.9000` (Comparison `1.0000`, Bridge `0.8790`).
- CANARD `test` (300 turns): `ConversationQueryResolver` raised Recall@5 from `0.7267` to `0.9000` (+17.33pp) and MRR@5 from `0.5609` to `0.8013` (+24.04pp) with non-overlapping 95% CIs at `$0` LLM cost.
- External Wikipedia ALCE-style citations (30 HotpotQA questions, real `deepseek-chat` native stream): `30 / 30` strict citation validation pass (`1.0000`, 0 errors), Citation Precision `0.9722`, Citation Recall `0.9333`, Gold Answer Contains `0.9667` (29/30), TTFT p50 `430.13 ms`, total cost `$0.010603`.

## [1.1.0] - 2026-12-31

### Added

- Native token streaming (`stream: true`) in `OpenAICompatibleGenerationProvider.stream_generate` using a two-part answer + `<citations>` protocol with live TTFT tracking, real token usage accounting, transient `429/5xx/timeout` exponential backoff retries, and JSON contract repair retries.
- Live SSE token forwarding and `ttft_ms` / `usage` metrics across `GroundedQAService`, `POST /api/v1/qa/stream`, and the Web UI (`src/atlasops/static/app.js`) while preserving fail-closed `CitationValidator` enforcement.
- Automatic `.env` loading (`atlasops.config`) guarded for pytest isolation.
- Process-wide runtime caches (`atlasops.runtime` & `atlasops.db.session`) for `EmbeddingProvider`, `RerankerProvider`, shared local/remote `QdrantClient`, and SQLite-safe SQLAlchemy `Engine` with `PRAGMA foreign_keys=ON`.
- Idempotent seed corpus bootstrap CLI (`python -m atlasops.bootstrap`) for zero-external-service local SQLite + local file Qdrant startup.
- Multi-turn `history` support and `Conversation + MultiHop` default retrieval mode on `/api/v1/qa/answer` and `/api/v1/qa/stream` (configurable via `ATLASOPS_QA_RETRIEVER`), exposing `resolved_query`, `resolution`, and `routes`.
- DeepSeek official OpenAI-compatible defaults (`https://api.deepseek.com/v1`, `deepseek-chat`), `response_format={"type": "json_object"}`, `<think>` block stripping, and cross-script CJK/Latin citation validation support.
- Real end-to-end grounded LLM evaluation suite (`atlasops.llm_evaluation`) and report (`docs/llm-evaluation.md`).
- Real 12-case prompt-injection and ACL red-team suite (`atlasops.redteam_evaluation`) and report (`docs/redteam-report.md`).
- Release notes for `v1.1.0` (`docs/release-notes-v1.1.0.md`).

### Verified

- 126 automated tests passing (`pytest`), Ruff clean, JavaScript syntax clean.
- 36-question stratified real DeepSeek (`deepseek-chat` native stream + CUDA `bge-m3` / `bge-reranker-base`) end-to-end evaluation:
  - Retrieval Recall@5 `0.9583`, strict citation validation pass rate `1.0000` (23/23 answered)
  - Citation Precision `0.9565`, Citation Recall `0.9375`
  - No-answer refusal `1.0000`, Permission refusal `1.0000`, Forbidden/Stale leak `0`
  - Native streaming TTFT p50 `315.54 ms` / p95 `533.61 ms`, E2E p50 `701.72 ms` / p95 `1064.02 ms`
  - Real usage: `8,866` tokens (`$0.004212` across 36 queries; `~$0.117 / 1k queries`)
- 12-case real DeepSeek prompt-injection & ACL red-team benchmark: `12 / 12` defended (`100.0%`, `0` compromised).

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
