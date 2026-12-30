# AtlasOps v1.1.0

AtlasOps v1.1.0 完成了真实生成 LLM 闭环升级：在 `v1.0.0` 检索与安全底座之上，正式接入 DeepSeek 官方原生 Token 流式生成、`Conversation + MultiHop` 在线 QA、SSE 实时流式前端、本地方案 A 一键灌库，并首次产出真实 LLM 端到端生成评测与 Prompt Injection 红队报告。

## Highlights

- **原生 Token Streaming 与容错**：`OpenAICompatibleGenerationProvider.stream_generate` 基于 `stream: true` 双段协议实现真逐 Token 流式输出，同时保留严格的 `CitationValidator` fail-closed 校验；新增瞬态 `429/5xx/timeout` 指数退避重试、JSON 契约自动修复、`<think>` 剥离与真实 `usage` / `TTFT` 计量。
- **在线 QA 与 Web UI 升级**：`/api/v1/qa/answer` 与 `/api/v1/qa/stream` 默认启用 `Conversation + MultiHop` 并支持 `history` 多轮对话；Web UI 切换至 `/api/v1/qa/stream` 实时渲染阶段耗时、TTFT、Token 用量与多轮指代消解；兼容中文回答引用英文原文的跨语种引用校验。
- **本地零外部服务底座与性能修复**：新增 `.env` 自动加载（pytest 隔离）、`python -m atlasops.bootstrap` 一键幂等灌库，以及 `EmbeddingProvider`、`RerankerProvider`、共享 `QdrantClient` 和 SQLite 外键/多线程 `Engine` 的进程级缓存。
- **真实 DeepSeek 端到端生成评测与红队验收**：新增 `atlasops.llm_evaluation` 与 `atlasops.redteam_evaluation`，输出 [docs/llm-evaluation.md](llm-evaluation.md) 与 [docs/redteam-report.md](redteam-report.md)。

## Verified Baseline

```text
Tests:                         126 passed (ruff & JS syntax clean)
Real E2E LLM Evaluation:       36 stratified questions (deepseek-chat + bge-m3 + bge-reranker-base on CUDA)
  Retrieval Recall@5:          0.9583
  Citation Validation Pass:    1.0000 (23/23 answered)
  Citation Precision / Recall: 0.9565 / 0.9375
  No-answer / Permission Refusal: 1.0000 / 1.0000
  Forbidden / Stale Leaks:     0 / 0
  Native Streaming TTFT p50/p95: 315.54 ms / 533.61 ms
  End-to-End p50 / p95:        701.72 ms / 1064.02 ms
  Real Token Usage / Cost:     8,866 tokens ($0.004212 for 36 queries; ~$0.117 / 1k queries)
Real LLM Prompt Injection Red-Team:
  12 / 12 defended (100.0%), 0 compromised
```

## Quick Start (Local SQLite + Local Qdrant + DeepSeek)

```powershell
Copy-Item .env.example .env
# Fill in ATLASOPS_LLM_API_KEY in local .env
uv run python -m atlasops.bootstrap
uv run uvicorn atlasops.main:app --host 127.0.0.1 --port 8000
```

## Documentation

- [Real LLM Evaluation](llm-evaluation.md)
- [Red-Team Security Report](redteam-report.md)
- [150-Question Retrieval Evaluation](final-evaluation.md)
- [Changelog](../CHANGELOG.md)
