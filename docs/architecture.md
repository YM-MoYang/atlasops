# AtlasOps 系统架构（v2.0.0）

![AtlasOps v2.0.0 架构图](architecture.svg)

## 目标

构建一个支持多租户、可引用溯源、可评测、可审计的企业 RAG 知识库 / SRE Evidence Copilot，聚焦研发运维场景的权限隔离、版本冲突、原生流式可信问答与工程化可复现验收。

## 核心在线链路

```text
Web UI (Chat / Upload / Document Management & Audit) / API client
  -> FastAPI REST + SSE (/readyz, /metrics, sliding-window rate limiter)
  -> HS256 Bearer JWT / hybrid / dev_headers trusted context
  -> deterministic EN/ZH conversation resolver (zero LLM)
  -> rule-based multi-hop planner
  -> tenant + ACL + current + effective-date pre-filter
  -> bge-m3 Dense (Qdrant, cached) + BM25 Sparse (fingerprint-cached)
  -> weighted RRF
  -> bge-reranker-base Cross-Encoder (cached)
  -> chunk dedupe + fused evidence + stale-version DB recheck
  -> XML-escaped grounded evidence pack
  -> DeepSeek / OpenAI-compatible native token stream (stream: true)
  -> verbatim quote/span & cross-script citation validation (fail-closed)
  -> live SSE tokens + structured answer + TTFT/usage + evidence + stage trace
```

## 离线摄取、持久 Worker 与一致性

```text
Upload / revision
  -> ACL group validation + rate limit + immutable audit_logs
  -> SHA-256 dedupe + content-addressed object storage
  -> queued ingestion_jobs (BackgroundTasks in dev / persistent atlasops.worker in prod)
  -> Markdown / TXT / text-PDF parsing -> parent-child chunking
  -> current-revision gate -> atomic Dense replacement + BM25 cache invalidation
  -> succeeded / failed + retry + stale-running crash recovery

List / Activate / Delete / Reconcile
  -> GET /api/v1/documents (strict tenant + ACL filtering)
  -> tenant_admin + matching ACL for delete / activate revision
  -> DB <-> Qdrant reconciler (detect & repair missing/stale vectors)
  -> audit_logs compliance trail + GET /api/v1/admin/audit-events
```

## 权限与安全边界

- 生产模式（`ATLASOPS_AUTH_MODE=jwt`）强制校验 HS256 Bearer JWT 签名、`exp`、`iss` 与租户/组/角色声明，拒绝明文开发头。
- 检索与文档列表均在数据源层执行租户与 ACL 前置过滤，并对命中结果做数据库 `is_current` 与有效期二次复核。
- 模型无法修改租户和用户组上下文；`tenant_admin` 同样受文档 ACL 约束。
- 证据经 XML 实体转义包裹，并经 `CitationValidator` 逐字原文 span 校验（已通过 12 项真实 DeepSeek Prompt Injection 红队验证）。

## 可观测性与 CI

- SSE 事件：`trace -> live token -> answer (TTFT & usage) -> done`，失败为 `error -> done(failed)`。
- 运维端点：`GET /health`、`GET /readyz`（校验 DB + Qdrant）、`GET /metrics`（Prometheus 文本格式）。
- 持续集成：[.github/workflows/ci.yml](../.github/workflows/ci.yml) 在每次提交自动执行锁文件校验、Ruff、140 项 Pytest（含 Alembic 迁移回放）、种子契约、150 题零泄露回归门禁与全部前端 JS 语法检查。

## 明确非目标

- 自主 Agent 工具循环、任意代码执行或无人审批的外部工单写回。
- 扫描件 OCR 与复杂多端 SaaS 连接器。
- 用大模型自评分代替规则/公开数据集验证。
