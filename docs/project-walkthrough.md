# AtlasOps 项目正向导读

本文用于从零开始重新理解当前仓库。建议按章节顺序阅读：先理解权限与数据模型底座，再顺着摄取、检索、多跳/多轮、问答与 Web UI 逐层展开。

## 1. 当前版本边界（`v2.0.0`）

当前项目已经完成：

- Python 3.12 + uv 工程环境、自动 `.env` 加载、进程级模型/Qdrant/DB 单例缓存与一键灌库（`python -m atlasops.bootstrap`）。
- FastAPI 完整 REST + 原生 token SSE 服务、`/readyz` 与 `/metrics` 可观测接口、滑动窗口限流（`429`），以及零外部 CDN 三标签 Web UI（聊天/多轮会话持久化 + 文档上传与重试 + 文档版本管理/回切/删除/审计面板）。
- 多租户、用户组、文档版本与有效期的访问控制模型，支持 HS256 Bearer JWT（`jwt` / `hybrid` / `dev_headers`）认证，以及结构化 `audit_logs` 审计日志与管理员删除/版本回切一致性。
- 双租户合成语料与 150 道评测题（100 Core + 20 MultiHop + 30 Extension），以及 BEIR（SciFact / NFCorpus）、HotpotQA、CANARD 与外部 Wikipedia 30 题 ALCE 引用基准评测（Bootstrap 95% CI）。
- SQLAlchemy 10 表文档/审计模型和 4 份 Alembic 迁移（兼容 PostgreSQL 与本地 SQLite）。
- 上传 API、SHA-256 去重、内容寻址本地存储、Markdown/TXT/文本型 PDF 解析、父子块切分、常驻崩溃恢复摄取 Worker（`atlasops.worker`）与 DB ↔ Qdrant 对账修复器（`atlasops.reconciliation`）。
- 真实 `BAAI/bge-m3` Dense、带指纹缓存的 BM25 Sparse、Weighted RRF Hybrid、`BAAI/bge-reranker-base` Cross-Encoder 重排、确定性多跳与中英文多轮指代解析。
- Evidence-only 问答、精确 quote/span 与中英文跨语种引用校验、防提示注入转义（12/12 真实 DeepSeek 红队防线）、原生 `stream: true` 流式生成（默认适配 DeepSeek 官方 API，保留离线 `extractive` fallback）。
- 容器编排（`Dockerfile` + `docker-compose.yml`）、GitHub Actions CI 流水线（Ruff + Alembic + 140 项 Pytest + 回归门禁）与真实无头 Edge CDP 浏览器 E2E（6/6 通过 + `docs/demo.webm` 真实录屏）。

当前项目明确不包含：

- 扫描件 OCR、复杂跨页表格版面解析与企业 SaaS 外部连接器（Confluence/SharePoint/飞书）。
- 外部 IdP（Keycloak/Authentik）OIDC 联动与 10 万级多节点 PostgreSQL/Qdrant 集群压测。
- 多 Agent 自主循环与外部业务系统写操作。

## 2. 框架是怎样创建的

### 第一步：创建隔离工程

在 D 盘建立 `D:\AtlasOps`，使用 `uv` 创建 Python 3.12 环境。所有依赖、测试和虚拟环境都放在项目目录中，不污染全局 Python。

核心文件是 `pyproject.toml`：

- 第 1～10 行声明项目名称、版本和运行依赖 FastAPI、Uvicorn。
- 第 12～17 行声明测试依赖 Pytest、HTTP 客户端和 Ruff。
- 第 19～24 行指定 Hatchling 构建后端和 `src/atlasops` 包目录。
- 第 26～35 行固定 Pytest 和 Ruff 行为。

`uv.lock` 是锁文件，记录所有依赖的精确版本和传递依赖。它用于可复现安装，不用于业务逻辑阅读。

### 第二步：建立最小 Web 服务

`src/atlasops/main.py` 只有 14 行：

- 第 1 行导入 FastAPI。
- 第 3～7 行创建应用并设置 Swagger 页面显示的标题、描述和版本。
- 第 10 行声明 `GET /health` 路由。
- 第 11～13 行返回稳定的健康检查 JSON。

`tests/test_health.py` 第 6～10 行通过 TestClient 验证状态码和响应体。这个测试的意义不是业务功能，而是确认包能被导入、FastAPI 能启动、路由能响应。

### 第三步：先建立安全领域模型

`src/atlasops/access.py` 是实现细节最关键的模块。

| 行号 | 内容 | 作用 |
|---|---|---|
| 12～14 | `UserRole` | 定义普通员工和租户管理员 |
| 17～21 | `AccessDeniedReason` | 区分内部拒绝原因 |
| 24～47 | `UserContext` | 服务端可信的调用者上下文 |
| 50～78 | `DocumentAccessScope` | 文档版本的安全元数据 |
| 81～88 | `RetrievalScope` | 传给检索后端的强制过滤条件 |
| 91～94 | `AccessDecision` | 访问结果和内部拒绝原因 |
| 97～119 | `evaluate_document_access` | 集中执行访问判断 |
| 122～133 | `build_retrieval_scope` | 从认证上下文生成检索过滤条件 |

`UserContext` 使用 `frozen=True`，创建后不可修改；`groups` 使用 `frozenset`，避免被模型或调用方原地追加权限。

`evaluate_document_access` 的判断顺序是：

1. 用户租户必须等于文档租户。
2. 文档版本必须是当前版本。
3. 当前时间不能早于生效时间。
4. 当前时间必须早于失效时间。
5. 用户组必须与文档 ACL 组有交集。

管理员角色不会自动跳过这些条件。管理员若需要访问文档，仍要拥有匹配 ACL 组或经过独立授权流程。

### 第四步：定义数据与评测契约

`src/atlasops/seed.py` 将种子数据从松散 JSON 转成类型安全对象。

| 行号 | 内容 | 作用 |
|---|---|---|
| 22～28 | `QuestionCategory` | 六类评测场景 |
| 31～36 | `TenantSeed` | 租户及其合法用户组 |
| 39～54 | `UserSeed` | 用户及转换为 `UserContext` |
| 57～85 | `DocumentSeed` | 文档版本、路径、ACL 和有效期 |
| 88～98 | `EvalQuestion` | 问题、答案、证据和禁止证据 |
| 101～117 | `SeedPack` | 一次加载后的完整只读数据集 |
| 120～121 | `default_seed_root` | 默认定位 `data/seed` |
| 124～144 | JSON 加载器 | 支持 JSON 数组和 JSONL |
| 147～277 | `load_seed_pack` | 加载并执行全部数据一致性检查 |
| 279～292 | `main` | 输出可复现的数据规模统计 |

`load_seed_pack` 的检查顺序：

1. 租户、用户、revision 和问题 ID 必须唯一。
2. 用户组必须是租户声明过的组。
3. 文档 ACL 组也必须属于对应租户。
4. 文档路径不能绝对路径、不能包含 `..`，并且文件必须存在。
5. 每个逻辑文档在租户范围内必须恰好有一个当前版本。
6. 可回答问题必须有标准证据；不可回答问题不能有标准证据。
7. 标准证据必须属于提问用户所在租户且当前可访问。
8. 权限题的禁止证据必须确实对提问用户不可访问。

路径检查分两层：`DocumentSeed` 第 70～76 行拒绝路径穿越；`load_seed_pack` 第 181～185 行再用 `resolve()` 确认最终文件仍在种子目录中。

## 3. 核心底座文件清单（早期基线导读）

> 注：下表按最初逐模块搭建顺序整理，方便从零理解底座架构；`v1.1.0`～`v2.0.0` 新增的 JWT 认证、限流、审计日志、BM25 缓存、常驻 Worker、DB ↔ Qdrant 对账、Docker Compose、CI、公开基准评测与文档管理面板，完整目录见仓库根 `README.md` 与 `docs/architecture.md`。

### 代码与测试

| 文件 | 行数 | 说明 |
|---|---:|---|
| `src/atlasops/__init__.py` | 4 | 包标识和版本 |
| `src/atlasops/main.py` | 14 | FastAPI 应用和健康检查 |
| `src/atlasops/access.py` | 134 | 租户与文档 ACL |
| `src/atlasops/seed.py` | 263 | 种子数据和评测集加载校验 |
| `src/atlasops/db/__init__.py` | 30 | 数据库对象导出 |
| `src/atlasops/db/base.py` | 19 | SQLAlchemy 声明基类和约束命名 |
| `src/atlasops/db/models.py` | 300 | 9 张业务表模型 |
| `src/atlasops/db/session.py` | 25 | 数据库引擎和 FastAPI 会话依赖 |
| `src/atlasops/parsing.py` | 175 | Markdown/TXT/PDF 基础解析 |
| `src/atlasops/storage.py` | 80 | ObjectStore 协议和本地内容寻址存储 |
| `src/atlasops/chunking.py` | 179 | parent/child 块切分 |
| `src/atlasops/ingestion.py` | 173 | 可重试摄取 worker 和任务状态 |
| `src/atlasops/embedding.py` | 187 | 哈希 fallback 与真实 SentenceTransformer Embedding |
| `dense_index.py` / `dense_filters.py` | 357 / 63 | Qdrant 索引、查询前安全过滤 |
| `src/atlasops/retrieval.py` | 200 | 安全 Dense 检索、数据库复核和 parent 展开 |
| `src/atlasops/api/retrieval.py` | 76 | 检索 HTTP 接口 |
| `generation.py` / `citations.py` | 200 / 174 | 生成协议、精确引文 span 和支持度校验 |
| `qa.py` / `api/qa.py` / `evaluation.py` / `evaluation_cli.py` | 127 / 90 / 351 / 103 | QA、引用拒答、指标与真实模型 CLI |
| `reranking.py` / `hybrid.py` / `sparse.py` | 228 / 192 / 347 | Reranker、RRF、BM25 与统一候选 |
| `src/atlasops/uploads.py` | 231 | 去重、revision 切换和任务入队服务 |
| `src/atlasops/api/auth.py` | 25 | 开发期身份头解析 |
| `src/atlasops/api/dependencies.py` | 50 | 存储与后台任务调度依赖 |
| `src/atlasops/api/uploads.py` | 80 | 上传 HTTP 接口 |
| `src/atlasops/api/jobs.py` | 80 | 摄取任务查询和重试接口 |
| `tests/test_health.py` | 11 | 健康接口测试 |
| `tests/test_access.py` | 125 | ACL 允许、拒绝和输入校验测试 |
| `tests/test_seed.py` | 85 | 数据规模、分类、版本和权限一致性测试 |
| `tests/test_database.py` | 226 | 模型关系、约束和迁移回放测试 |
| `tests/test_parsing.py` | 110 | Markdown、TXT 和 PDF 解析测试 |
| `tests/test_chunking.py` | 106 | 父子块预算、标题分组和页码测试 |
| `tests/test_uploads.py` | 269 | 上传、任务、去重、worker 与 retry 测试 |
| `tests/test_embedding.py` | 82 | 哈希 fallback、真实模型适配器与向量测试 |
| `tests/test_dense_index.py` | 337 | Qdrant payload、批次、替换、删除和 100 文档测试 |
| `tests/test_retrieval.py` | 337 | 租户、ACL、有效期、无答案和 API 检索测试 |
| `test_reranking.py` / `test_hybrid.py` / `test_sparse.py` / `test_generation.py` / `test_qa.py` / `test_citations.py` / `test_evaluation.py` | 191 / 246 / 344 / 121 / 206 / 124 / 47 | 重排、RRF、Sparse、生成、引用、QA 与评测测试 |

### 数据清单

| 文件 | 行数 | 说明 |
|---|---:|---|
| `data/seed/tenants.json` | 13 | 2 个租户和合法组 |
| `data/seed/users.jsonl` | 7 | 6 个用户 |
| `data/seed/documents.jsonl` | 11 | 10 个文档版本 |
| `data/seed/questions.jsonl` | 101 | 100 道评测题 |
| `data/seed/README.md` | 6 | 合成数据声明 |

### 语料文件

| 文件 | 行数 | 内容 |
|---|---:|---|
| `data/seed/corpus/acme/payment-502-playbook.md` | 25 | 502 触发阈值、P1、应急动作和回滚 |
| `data/seed/corpus/acme/token-rotation-v1.md` | 10 | 已失效的 90 天生产轮换策略 |
| `data/seed/corpus/acme/token-rotation-v2.md` | 21 | 当前 30 天策略和 24 小时重叠 |
| `data/seed/corpus/acme/incident-severity.md` | 13 | P0～P3 响应和沟通表 |
| `data/seed/corpus/acme/backup-policy.md` | 9 | 加密、35 天保留和季度恢复 |
| `data/seed/corpus/globex/platform-handbook.md` | 6 | Globex 基础生产规范 |
| `data/seed/corpus/globex/cache-outage.md` | 13 | 缓存降级阈值和安全操作 |
| `data/seed/corpus/globex/token-policy.md` | 10 | Globex 60 天 token 策略 |
| `data/seed/corpus/globex/fee-policy.md` | 10 | 国内、跨境和拒付费用表 |
| `data/seed/corpus/globex/release-checklist.md` | 11 | canary、指标和签核要求 |

### 配置和项目文档

| 文件 | 行数 | 说明 |
|---|---:|---|
| `pyproject.toml` | 57 | 核心依赖、可选 ML 组与 CUDA 索引配置 |
| `alembic.ini` | 40 | Alembic 配置 |
| `migrations/env.py` | 60 | Alembic 在线/离线环境 |
| `migrations/versions/ca25e125ae7a_initial_document_model.py` | 279 | 首个数据库结构迁移 |
| `migrations/versions/bfd9b3f6de5e_deduplicate_content_per_tenant.py` | 33 | 租户内 checksum 唯一约束 |
| `migrations/versions/5bf6d13fda4a_add_parent_child_chunk_kind.py` | 43 | 父子块类型及约束 |
| `uv.lock` | 2329 | 含 CPU/GPU 平台依赖的锁文件，只做定向查询 |
| `.env.example` | 34 | 数据库、真实模型、阈值、Hybrid、Reranker 与生成配置 |
| `.gitignore` | 27 | 忽略虚拟环境、IDE 元数据、密钥、本地计划和原始数据 |
| `README.md` | 63 | 项目入口、启动方式和数据概况 |
| `CONTRIBUTING.md` | 20 | 上下文安全和代码卫生规范 |
| `docs/architecture.md` | 62 | 目标链路、离线摄取、权限和引用契约 |
| `docs/access-control.md` | 20 | ACL 设计原则和领域对象 |
| `docs/data-card.md` | 61 | 数据来源、分布、版本和限制 |
| `docs/data-quality-review.md` | 专项 | Day 2 数据校验逐行导读 |
| `docs/database-model.md` | 专项 | 数据库表、关系和约束说明 |
| `docs/upload-api.md` | 142 | 上传、异步任务、父子块和限制 |
| `docs/dense-index.md` | 117 | Embedding、Qdrant schema、批量和删除设计 |
| `docs/project-walkthrough.md` | 本文件 | 正向阅读指南 |

## 4. 数据之间怎样关联

### 租户与用户

- `tenant-acme` 的合法组：`all`、`ops`、`payments`、`security`、`sales`。
- `tenant-globex` 的合法组：`all`、`platform`、`security`、`finance`。
- `acme-sales-1` 只能看到 `all` 和 `sales` 文档，因此不能检索支付手册和备份策略。
- `globex-platform-1` 能看到平台和发布文档，但不能读取财务费用表。

### 文档版本

- `acme-token-policy` 有两份 revision。
- `r1` 是已失效的 90 天策略。
- `r2` 是当前生效的 30 天策略。
- 评测题只允许把当前 `r2` 当作标准证据，防止旧版本污染答案。
- 其他逻辑文档各只有一个当前版本。

### 评测题

| 类型 | 数量 | 题号 |
|---|---:|---|
| `single_hop` | 10 | q001～q010 |
| `multi_hop` | 4 | q011～q013、q015 |
| `table` | 4 | q014、q016～q018 |
| `version` | 3 | q019～q021 |
| `no_answer` | 4 | q022～q025 |
| `permission` | 5 | q026～q030 |

每道题包含提问用户、标准答案、是否可回答、标准证据和禁止证据。权限题通过 `forbidden_evidence` 记录“系统即使检索到也不能返回”的文档。

## 5. 测试与代码的对应关系

### 健康接口

`tests/test_health.py` 验证应用可启动和 `/health` 返回固定结构。

### ACL

`tests/test_access.py` 验证：

- 匹配租户、组和时间时允许访问。
- 跨租户、非当前版本、未生效、已失效和无组交集时拒绝。
- 租户管理员不能绕过文档 ACL。
- 检索范围来自服务端用户上下文。
- 无时区时间和倒置有效期无法通过模型校验。

### 种子数据

`tests/test_seed.py` 验证：

- 2 个租户、6 个用户、10 个文档版本和 100 道题。
- 六类问题全部存在。
- 每个逻辑文档恰有一个当前版本。
- 权限题的禁止证据确实不可访问。
- 无答案题没有标准证据。

### 数据库与迁移

`tests/test_database.py` 验证：

- 首个 Alembic 迁移创建全部 9 张业务表。
- 租户、用户组、文档、ACL、父子 chunk 和摄取任务可以读写。
- 同一逻辑文档只能有一个当前 revision。
- 历史 revision 可以保留。
- 未声明的租户组会被外键拒绝。

### 上传与解析

`tests/test_parsing.py` 验证：

- Markdown 保留标题路径。
- TXT 按段落生成初步 chunk。
- PDF 保留页码。
- 不支持的类型和非法 UTF-8 被拒绝。

`tests/test_uploads.py` 验证：

- 上传后创建 revision、ACL、chunk 和摄取任务。
- 同租户相同 checksum 只保存一次。
- 新内容替换旧 current revision。
- 上传者不能授予自己不拥有的 ACL 组。
- 上传后任务保持 queued 并进入 dispatcher。
- worker 把 queued 任务推进到 succeeded。
- parent/child chunk 通过外键关系连接。
- 失败任务可以通过 retry API 回到 queued。

### Dense 索引

`tests/test_embedding.py` 与 `tests/test_dense_index.py` 验证确定性向量、child-only payload、批次写入、旧版本清理、删除和 100 文档索引；详细设计见 [Dense 索引设计](dense-index.md)。

## 6. Day 2 数据质量专项

今天的题型修正、加载器约束、统计命令和测试逐行说明已拆分到 [Day 2 数据质量专项](data-quality-review.md)。

## 7. 建议的正向阅览顺序

在 `D:\AtlasOps` 中按以下顺序执行。

### 第一步：确认版本状态

```powershell
git status --short --branch
git log --oneline --decorate -5
git ls-files
```

检查目标：

- 工作区没有未预期修改。
- `git ls-files` 不包含 `local/`、`.venv/`、日志和密钥。

### 第二步：确认环境

```powershell
uv sync
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

当前预期结果是 140 个测试通过，Ruff 无错误。真实模型离线评测需要 `uv sync --extra ml` 与本地模型缓存。

### 第三步：理解最小服务

依次阅读：

1. `pyproject.toml` 第 1～35 行。
2. `src/atlasops/main.py` 第 1～13 行。
3. `tests/test_health.py` 第 1～10 行。

运行：

```powershell
uv run uvicorn atlasops.main:app --reload
Invoke-RestMethod http://127.0.0.1:8000/health
```

### 第四步：理解 ACL

依次阅读：

1. `src/atlasops/access.py` 第 24～47 行，理解可信用户上下文。
2. 第 50～78 行，理解文档版本安全元数据。
3. 第 97～119 行，逐条核对访问判断顺序。
4. `tests/test_access.py` 第 49～124 行，理解每个测试证明什么。

### 第五步：理解数据契约

依次阅读：

1. `src/atlasops/seed.py` 第 22～117 行，理解六个数据模型。
2. 第 124～144 行，理解 JSON 和 JSONL 如何加载。
3. 第 147～277 行，按错误检查顺序阅读。
4. `tests/test_seed.py` 全文。

### 第六步：查看真实数据

```powershell
Get-Content .\data\seed\tenants.json | ConvertFrom-Json
Get-Content .\data\seed\users.jsonl | ForEach-Object { $_ | ConvertFrom-Json }
Get-Content .\data\seed\documents.jsonl | ForEach-Object { $_ | ConvertFrom-Json }
Get-Content .\data\seed\questions.jsonl | ForEach-Object { $_ | ConvertFrom-Json } |
    Group-Object category | Format-Table Name,Count
```

然后再逐个阅读 `data/seed/corpus/acme` 和 `data/seed/corpus/globex` 下的语料。重点观察：

- 文档中的事实能否在评测题标准答案中找到。
- 历史版本和当前版本是否明确区分。
- 权限题对应的文档是否确实被 ACL 隔离。

### 第七步：理解整体架构

最后阅读：

1. `docs/architecture.md`，理解目标链路与当前边界。
2. `docs/access-control.md`，理解检索前置过滤。
3. `README.md`，了解项目入口和下一步。
4. `CONTRIBUTING.md`，了解文件和上下文边界。

## 8. 复述检查

完成阅览后，应能不看代码回答：

1. 为什么 ACL 判断必须先检查租户，再检查版本和用户组？
2. 为什么 `TENANT_ADMIN` 不能自动读取租户内所有文档？
3. 为什么检索前就要生成 `RetrievalScope`，不能生成后过滤？
4. 为什么文档需要逻辑 ID、revision ID 和 chunk ID 三种标识？
5. 为什么每个逻辑文档只能有一个当前 revision？
6. 为什么可回答题必须有标准证据，而无答案题不能有？
7. 为什么权限题还要记录禁止证据？
8. 当前 FastAPI 服务与 ACL/种子数据之间还缺少哪一层连接？
9. 上传接口写数据库时必须继续检查哪些租户、ACL 和版本约束？

## 9. 当前里程碑与后续演进

`v1.0.0` 基线及 `v1.1.0`～`v2.0.0` 全部四轮工程迭代（真实 DeepSeek 原生流式生成与红队防线、BEIR/HotpotQA/CANARD/Wikipedia ALCE 公开基准评测、HS256 JWT/限流/审计/BM25 缓存/常驻 Worker/DB↔Qdrant 对账/Docker Compose/GitHub Actions CI、Web UI 文档管理审计面板与真实 CDP 浏览器 E2E 录屏）均已完成。后续如继续向企业集群演进，可优先扩展：外部 OIDC（Keycloak/Authentik）接入、扫描件 OCR 与复杂表格解析、10 万+ chunk 多节点压测与在线公网演示部署。

