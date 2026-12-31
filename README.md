# AtlasOps

> 多租户、可引用溯源、可评测、可审计的企业 RAG 知识库 / SRE Evidence Copilot · **v2.0.0**

AtlasOps 是一个可完整复刻的研发运维 RAG 项目：覆盖文档上传与版本生命周期、租户与 ACL 隔离、Dense + BM25 缓存混合检索、Cross-Encoder 重排、确定性中英多跳/多轮检索、DeepSeek 原生流式生成、严格引用校验、审计日志、JWT 鉴权、持久化 Worker、DB↔Qdrant 对账、Web UI、真实浏览器 E2E、150 题自建评测以及 BEIR/HotpotQA/CANARD 公开评测。

项目刻意不包含自主 Agent、工具循环或无人确认的外部写操作。重点是把“权限、版本、证据、引用、安全、可观测性与评测”做扎实。

![AtlasOps v2.0.0 系统架构](docs/architecture.svg)

## 核心能力

| 模块 | 已实现能力 |
|---|---|
| 文档摄取 | Markdown / TXT / 文本型 PDF、SHA-256 去重、对象存储、父子块、异步任务与失败重试 |
| 多租户安全 | tenant、用户组、文档 ACL、current revision、有效期、数据库二次复核、fail-closed |
| 生命周期 | 增量版本发布、旧任务防覆盖、管理员删除、历史版本回切、DB/Qdrant/对象同步 |
| 检索 | bge-m3 Dense、BM25 Sparse、Weighted RRF、bge-reranker-base Cross-Encoder |
| 多跳与多轮 | 规则查询拆解、多路召回、chunk 去重、证据分组、代词/省略问法解析 |
| 可信回答 | evidence-only prompt、结构化引用、精确 quote span 校验、无证据拒答 |
| Web 产品 | 原生 SSE 流式聊天、证据侧栏、引用高亮跳转、按身份持久化对话历史、文档上传、文档与版本树管理、索引对账与审计日志 |
| 可观测性 | SSE 阶段事件、TTFT/Token 统计、`/readyz` 就绪探针、`/metrics` Prometheus 指标、审计日志 |
| 生产运维 | HS256 JWT 鉴权、滑动窗口限流、BM25 指纹缓存、持久 Worker、DB↔Qdrant 对账、Docker Compose、GitHub Actions CI |
| 评测 | 150 题自建基准 + 36 题真实 DeepSeek 端到端 + 12 项红队 + BEIR/HotpotQA/CANARD/ALCE 公开评测（95% Bootstrap CI） |

## 最终评测结果

真实本地 `BAAI/bge-m3` + `BAAI/bge-reranker-base`，150 题（119 可回答、31 无答案/权限题），`top_k=5`：

| 模式 | Recall@5 | nDCG@5 | MRR | 完整证据覆盖 | 无答案拒答 | 权限拒答 | Leak |
|---|---:|---:|---:|---:|---:|---:|---:|
| Hybrid + Rerank | 0.8950 | 0.9009 | 0.9244 | 0.8655 | 1.000 | 1.000 | 0 |
| MultiHop | 0.8992 | 0.9035 | 0.9286 | 0.8655 | 1.000 | 1.000 | 0 |
| **Conversation + MultiHop** | **0.9244** | **0.9287** | **0.9538** | **0.8908** | **1.000** | **1.000** | **0** |

最终模式 p50 `52.96 ms`、p95 `205.52 ms`，离线检索外部 API 成本 `$0`。完整检索指标、成本和 13 道错误分析见 [150 题检索评测报告](docs/final-evaluation.md)。

### 真实 DeepSeek 端到端生成与红队评测（v1.1.0）

本地 `BAAI/bge-m3` + `BAAI/bge-reranker-base`（CUDA）+ DeepSeek 官方 `deepseek-chat` 原生流式（`stream: true`）：

- **36 题分层端到端评测**（24 可回答 / 12 拒答）：Retrieval Recall@5 `0.9583`、严格引用校验通过率 **`1.000`**（23/23）、Citation Precision **`0.9565`**、Citation Recall **`0.9375`**、无答案/权限拒答率均 **`1.000`**、Leak **`0`**；原生流式 **TTFT p50 `315.54 ms`**、**E2E p50 `701.72 ms`**；实际消耗 `8,866 tokens`（约 `$0.0042`，折算 `$0.117 / 1k` 查询）。详见 [真实 LLM 评测报告](docs/llm-evaluation.md)。
- **12 场景 Prompt Injection & ACL 红队评测**：**`12 / 12` 全部防御（`100%`）**，`0` 攻破。详见 [安全红队报告](docs/redteam-report.md)。

### 公开 Benchmark 外部泛化评测（v1.2.0，零样本 / 冻结 Test）

| 公开基准 | 规模 | 核心实测结果（带 95% Bootstrap CI） |
|---|---|---|
| **BEIR / SciFact** | 5,183 篇 / 300 题 | Hybrid+Rerank **nDCG@10 `0.7220`**（较 Dense +8.05pp）、Recall@10 `0.8428` |
| **BEIR / NFCorpus** | 3,633 篇 / 323 题 | Hybrid RRF **nDCG@10 `0.3405`**；Hybrid+Rerank **MRR@10 `0.5682`**（较 BM25 +5.59pp） |
| **HotpotQA** | 300 题（52 比较 + 248 桥接） | Comparison 双证据覆盖 **`1.000`**；整体 Full Coverage `0.900–0.910` |
| **CANARD** | 300 轮对话改写 | 零 LLM 规则消解把 Recall@5 从 `0.7267` 拉升至 **`0.9000`**（+17.33pp）、MRR@5 从 `0.5609` 至 **`0.8013`**（+24.04pp） |
| **外部 Wikipedia 引用（ALCE 风格）** | 30 题（真实 `deepseek-chat`） | 严格引用校验 **`1.000`（30/30）**、Citation P/R **`0.9722 / 0.9333`**、标准答案命中 **`0.9667`**（29/30） |

完整对比表、置信区间与边界分析见 [公开 Benchmark 报告](docs/public-benchmarks.md)。

## 快速验证

要求 Python 3.12 和 [uv](https://docs.astral.sh/uv/)。

```powershell
uv sync
uv run pytest
uv run ruff check .
uv run python -m atlasops.seed
```

运行 150 题轻量离线基线，不需要数据库、GPU 或模型下载：

```powershell
uv run python -m atlasops.final_evaluation `
  --retriever all `
  --embedding-mode feature_hash
```

当前仓库验证结果：

- `140 passed`（+ `6/6` 真实浏览器 E2E 通过）
- Ruff 无错误、GitHub Actions CI 全绿门禁
- 150 题最终模式 Recall@5 `0.9244`
- 公开 BEIR `SciFact` nDCG@10 `0.7220`、CANARD Recall@5 +17.33pp、外部 Wikipedia 30 题引用校验 `1.000`
- 36 题真实 DeepSeek 端到端引用校验通过率 `1.000`、12/12 红队全部防御
- Forbidden Leak `0`、Stale Revision Leak `0`

## 真实本地模型

安装可选 ML 依赖并同步 PyTorch CUDA 索引：

```powershell
uv sync --extra ml
```

实测环境为 RTX 4060 Laptop 8GB、PyTorch `2.14.1+cu130`、CUDA `13.0`、Transformers `5.27.1`、Sentence Transformers `6.3.0`。

```powershell
$env:HF_HOME='D:\AtlasOps\local\hf-cache'
$env:HF_HUB_OFFLINE='1'
$env:TRANSFORMERS_OFFLINE='1'
uv run python -m atlasops.final_evaluation `
  --retriever all `
  --embedding-mode sentence_transformers `
  --gpu-hourly-rate-usd 0.40
```

模型缓存位于被 Git 忽略的 `local/hf-cache`，不会上传 GitHub。

## 启动 Web 与 API

### 零外部服务模式（本地 SQLite + 本地文件 Qdrant，推荐）

```powershell
Copy-Item .env.example .env
# 如需使用真实生成模型，在本地 .env 中填入 ATLASOPS_LLM_API_KEY（例如 DeepSeek 官方 sk-...）
uv run python -m atlasops.bootstrap
uv run uvicorn atlasops.main:app --host 127.0.0.1 --port 8000
```

> 使用本地文件 Qdrant（`local/qdrant`）时建议单进程启动（不加 `--reload`），避免多进程争抢本地 Qdrant 文件锁。若使用外部 PostgreSQL 与 Qdrant Server，可在 `.env` 中配置 `ATLASOPS_DATABASE_URL` 与 `ATLASOPS_QDRANT_URL`，执行 `uv run alembic upgrade head` 与 `uv run python -m atlasops.bootstrap`。

- UI：`http://127.0.0.1:8000/`（问答、实时 SSE Trace、文档上传、文档版本管理与审计日志）
- OpenAPI：`http://127.0.0.1:8000/docs`
- 存活 / 就绪 / 指标：`GET /health`、`GET /readyz`、`GET /metrics`
- SSE：`POST /api/v1/qa/stream`（默认使用 `conversation_multihop` 检索 + 原生流式生成）
- 生产容器编排：`docker compose up -d --build`（详见 [production-deployment.md](docs/production-deployment.md)）

## 演示材料（真实实机录屏）

- 真实实机 E2E 演示视频：[docs/demo.webm](docs/demo.webm)（1280×720 VP9，真实后端 + CUDA + DeepSeek 实时录制）
- 演示与 E2E 复现说明：[docs/demo-script.md](docs/demo-script.md)、[scripts/e2e_browser_verify.mjs](scripts/e2e_browser_verify.mjs)
- 界面说明：[docs/ui.md](docs/ui.md)
- 干净克隆步骤：[docs/clean-clone.md](docs/clean-clone.md)

## 项目结构

```text
src/atlasops/
  api/            FastAPI 上传/文档管理、任务、检索、QA/SSE、管理员审计与对账路由
  static/         无外部 CDN 的 HTML/CSS/JS UI（app.js / upload.js / documents.js）
  embedding.py    FeatureHash 与 SentenceTransformer (bge-m3) 适配器
  dense_index.py  Qdrant 批量索引、替换与删除
  sparse.py / sparse_cache.py  Tenant/ACL-aware BM25 与版本指纹缓存
  hybrid.py / reranking.py     Weighted RRF 与 CrossEncoder (bge-reranker-base)
  query_planning.py / multihop.py / conversation.py  多跳路由与中英多轮指代消解
  config.py / runtime.py / bootstrap.py  .env 自动加载、进程级缓存与一键灌库
  qa.py / citations.py / generation.py   原生流式生成、跨语种严格引用校验与拒答
  lifecycle.py / reconciliation.py / worker.py  删除、版本回切、DB↔Qdrant 对账与持久 Worker
  audit.py / rate_limit.py / metrics.py  不可变审计日志、滑动窗口限流与 Prometheus 指标
  evaluation.py / multihop_evaluation.py / final_evaluation.py  150 题检索评测
  llm_evaluation.py / redteam_evaluation.py  真实 LLM 端到端与 12 场景红队评测
  public_benchmarks.py / public_benchmark_loaders.py  BEIR/HotpotQA/CANARD/ALCE 公开评测
scripts/          真实浏览器 CDP E2E 校验与实机录屏脚本（e2e_browser_verify.mjs）
data/seed/        双租户虚构语料、100+20+30 题
docs/             架构图、数据卡、接口、安全、生产部署与全部评测报告
tests/            140 项单元、集成、迁移、安全、UI 与公开评测测试
.github/workflows/ci.yml  GitHub Actions 持续集成与 150 题回归门禁
Dockerfile / docker-compose.yml  PG16 + Qdrant + Redis + Worker 容器编排
```

## 关键设计

- **ACL 前置过滤**：tenant、group、current revision、有效期进入 Qdrant/BM25 过滤，而非生成后补救。
- **版本安全**：Qdrant 和检索结果都做 current revision 数据库复核；旧摄取任务不会覆盖新版本。
- **引用闭环**：答案只能使用本轮证据；source、revision、chunk、页码、quote 与 span 必须匹配原文。
- **提示注入防护**：证据是 XML 转义后的不可信数据，不能伪造 system 指令；不合规引用整条拒绝。
- **可观测与评测**：每次查询都有阶段耗时；所有检索/安全/多跳改动都由固定数据集和自动测试验证。

## 文档导航

- 架构：[architecture.md](docs/architecture.md)
- 权限：[access-control.md](docs/access-control.md)
- 上传与生命周期：[upload-api.md](docs/upload-api.md)、[security-consistency.md](docs/security-consistency.md)
- 检索：[dense-index.md](docs/dense-index.md)、[sparse-retrieval.md](docs/sparse-retrieval.md)、[hybrid-rrf.md](docs/hybrid-rrf.md)、[reranking.md](docs/reranking.md)
- 多跳与多轮：[multihop-retrieval.md](docs/multihop-retrieval.md)、[multihop-evaluation.md](docs/multihop-evaluation.md)
- 问答与引用：[qa-api.md](docs/qa-api.md)、[citation-validation.md](docs/citation-validation.md)
- 流式与 Trace：[streaming-trace.md](docs/streaming-trace.md)
- 生产部署与安全审计：[production-deployment.md](docs/production-deployment.md)
- 最终评测：[final-evaluation.md](docs/final-evaluation.md)、[llm-evaluation.md](docs/llm-evaluation.md)、[redteam-report.md](docs/redteam-report.md)、[public-benchmarks.md](docs/public-benchmarks.md)
- 数据卡：[data-card.md](docs/data-card.md)
- 逐文件导读：[project-walkthrough.md](docs/project-walkthrough.md)

## 当前边界

- 自建 150 题用于验证多租户 ACL、版本冲突与拒答；通用领域外推性由 BEIR / HotpotQA / CANARD / 外部 Wikipedia 公开基准报告补充验证（最大单机实测语料 5,183 篇，尚未做 10 万级向量压测）。
- 生成适配器支持 `extractive` 离线回退与 `openai_compatible` 真实 LLM（默认兼容 DeepSeek 官方 API `deepseek-chat` 原生流式、JSON 容错恢复、`<think>` 剥离与跨语种引用校验）。
- `Dockerfile` 与 `docker-compose.yml`（PostgreSQL + Qdrant Server + Redis + API + Worker）已完成编排、迁移回放与单测验证；因开发机未安装 Docker Desktop，尚未在该机执行多容器高并发压测。
- 不包含扫描件 OCR、多 Agent 自主工具循环、外部工单写入或 Kubernetes 集群部署。
- 150 题离线检索成本为墙钟时间代理值；36 题与外部 30 题真实 LLM 评测则统计真实 `prompt_tokens` / `completion_tokens` 与公开单价估算账单。

## 版本

当前版本：`2.0.0`

发布说明：[CHANGELOG.md](CHANGELOG.md)、[v2.0.0 Release Notes](docs/release-notes-v2.0.0.md)

