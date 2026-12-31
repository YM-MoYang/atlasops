# AtlasOps v2.0.0 — SRE / CloudOps Evidence Copilot

AtlasOps `v2.0.0` 标志着项目从“可复现的 RAG 评测 MVP（v1.0.0）”完整进化为**端到端可信、外部公开评测可验证、具备生产基础设施与真实实机 E2E 闭环的企业级 SRE Evidence Copilot**。

## Highlights（v1.0.0 → v2.0.0 全链路演进）

- **真实 LLM 原生流式生成与端到端评测（v1.1.0）**：接入 DeepSeek 官方 `deepseek-chat` 原生 `stream: true` 双段协议，实测 TTFT p50 `315.54 ms`、36 题分层严格引用校验 `1.000`、12 项 Prompt Injection & ACL 红队 `12/12` 全部防御。
- **公开 Benchmark 外部泛化证明（v1.2.0）**：零样本冻结 Test 跑通 4 个外部公开数据集（含 95% Bootstrap CI）：
  - `BEIR / SciFact`（5,183 篇 / 300 题）：Hybrid+Rerank **nDCG@10 `0.7220`**（较 Dense +8.05pp）
  - `BEIR / NFCorpus`（3,633 篇 / 323 题）：Hybrid RRF **nDCG@10 `0.3405`**，Hybrid+Rerank **MRR@10 `0.5682`**
  - `HotpotQA`（300 题）：Comparison 双证据覆盖 **`1.000`**，整体 Full Coverage `0.900–0.910`
  - `CANARD`（300 轮）：零 LLM 规则消解将 Recall@5 从 `0.7267` 拉升至 **`0.9000`（+17.33pp）**、MRR@5 从 `0.5609` 至 **`0.8013`（+24.04pp）**
  - 外部 Wikipedia 30 题真实 DeepSeek 引用生成（ALCE 风格）：**30/30 引用校验通过（`1.000`）**、Citation P/R **`0.9722 / 0.9333`**、标准答案命中 **`0.9667`**
- **生产基础设施、性能与合规审计（v1.3.0）**：HS256 Bearer JWT 生产鉴权、不可变 `audit_logs` 表与 Alembic 迁移、滑动窗口限流、BM25 指纹缓存、DB↔Qdrant 一致性对账、崩溃恢复持久 Worker、`/readyz` & `/metrics`、6 服务 `docker-compose.yml` 与绿灯 GitHub Actions CI。
- **完整产品闭环与真实浏览器 E2E 实机录屏（v2.0.0）**：
  - 新增受 ACL 严格过滤的 `GET /api/v1/documents` 文档与版本树接口；
  - Web UI 新增「文档管理 & 审计」面板（版本树、历史版本回切、删除文档、索引对账、租户审计日志）、顶部角色切换与按 `(tenant, user)` 隔离的对话历史持久化；
  - 新增 [scripts/e2e_browser_verify.mjs](../scripts/e2e_browser_verify.mjs) 真实浏览器 E2E 验收脚本，对真实运行的 `uvicorn + SQLite + Qdrant + CUDA bge-m3/reranker + DeepSeek` 跑通 6/6 断言，并用 **2.49 MB / 2,174 帧 VP9 实机录屏** 替换原模拟视频 [docs/demo.webm](demo.webm)。

## Verified Baseline

- **自动化单测**：`140 passed`（含 Alembic 迁移回放、JWT/审计/限流/对账/Worker/公开评测/红队与 UI 契约）
- **真实浏览器 E2E**：`6 / 6 passed`（真实后端 + 真实 DeepSeek + 真实无头 Edge CDP）
- **CI 门禁**：GitHub Actions Ubuntu Linux 全绿（`uv lock --check`、`ruff`、`pytest`、`seed`、150 题零泄露门禁、`node --check` 全部 3 个前端脚本）

## Honest Boundaries

- `Dockerfile` 与 `docker-compose.yml`（PostgreSQL + Qdrant Server + Redis + API + Worker）已完成编排、迁移回放与单元测试验证；因开发机未安装 Docker Desktop，尚未在该机执行多容器高并发压测。
- 仍聚焦可控只读 Evidence Copilot，不包含自主 Agent 工具循环、外部系统写回或扫描件 OCR。

## Documentation

- [Real E2E & Live Demo Script](demo-script.md)
- [Production Deployment & Security Guide](production-deployment.md)
- [Public Benchmarks Report](public-benchmarks.md)
- [Real LLM Evaluation](llm-evaluation.md)
- [Red-Team Security Report](redteam-report.md)
- [Changelog](../CHANGELOG.md)
