# AtlasOps 生产基础设施、安全审计与运维指南（v1.3.0）

## 1. Docker Compose 编排

仓库根目录提供 [Dockerfile](../Dockerfile) 与 [docker-compose.yml](../docker-compose.yml)，包含 6 个角色：

| 服务 | 作用 | 持久化 / 健康检查 |
|---|---|---|
| `postgres` | PostgreSQL 16 权威元数据与 `audit_logs` 存储 | `atlasops_pgdata` + `pg_isready` |
| `qdrant` | Qdrant Server 向量索引 | `atlasops_qdrant` + `/healthz` |
| `redis` | 缓存与扩展消息基础设施 | `atlasops_redis` + `redis-cli ping` |
| `migrate` | 一次性初始化容器，执行 `alembic upgrade head` | 完成后启动 `api` 与 `worker` |
| `api` | FastAPI + Web UI（`ATLASOPS_DISPATCHER_MODE=database`） | `atlasops_storage` + `/readyz` |
| `worker` | 独立持久化摄取 Worker（`python -m atlasops.worker`） | 崩溃恢复超时 `running` 任务 |

启动方式：

```bash
export ATLASOPS_JWT_SECRET="<strong-random-secret>"
export ATLASOPS_LLM_API_KEY="<your-deepseek-key>"
docker compose up -d --build
```

> **如实说明**：`Dockerfile`、`docker-compose.yml` 与 Alembic 迁移已在本地通过结构验证与 SQLite 迁移回放测试，但开发机未安装 Docker Desktop，尚未在该开发机上执行多容器高并发压测。

---

## 2. 鉴权模式（HS256 JWT + 开发开关）

[src/atlasops/api/auth.py](../src/atlasops/api/auth.py) 由 `ATLASOPS_AUTH_MODE` 控制：

- `dev_headers`（本地开发默认）：读取 `X-Atlas-Tenant-Id`、`X-Atlas-User-Id`、`X-Atlas-Groups`、`X-Atlas-Role`。
- `jwt`（生产默认）：严格校验 `Authorization: Bearer <HS256 JWT>`，检查签名、`exp`、`iss` 与 `tenant_id / sub / groups / role`，直接忽略明文 `X-Atlas-*` 头。
- `hybrid`：优先校验 Bearer JWT；非生产环境下无 Bearer 时允许回退到开发头，生产环境（`ATLASOPS_ENV=production`）禁止回退。

---

## 3. 审计日志、限流与可观测性

- **审计日志（`audit_logs`）**：通过 Alembic 迁移 `8c2a9f41e01b` 创建，不随文档/租户级联删除；记录上传、删除、版本激活、对账等操作（允许与拒绝均留痕）。租户管理员可通过 `GET /api/v1/admin/audit-events` 查询本租户日志。
- **滑动窗口限流**：设置 `ATLASOPS_RATE_LIMIT_RPM=60` 启用按 `(tenant_id, user_id, scope)` 限流，超限返回 HTTP `429` + `Retry-After`。
- **就绪探针与指标**：
  - `GET /health`：存活探针（Liveness）。
  - `GET /readyz`：就绪探针（Readiness），校验数据库 `SELECT 1` 与 Qdrant 集合接口，任一异常返回 `503`。
  - `GET /metrics`：暴露 Prometheus 文本格式指标（QA 请求计数、延迟 summary、BM25 缓存 hit/miss/invalidate、审计与 Worker 任务计数）。

---

## 4. BM25 缓存、持久 Worker 与 DB ↔ Qdrant 对账

- **BM25 指纹缓存**（[sparse_cache.py](../src/atlasops/sparse_cache.py)）：按当前生效版本指纹缓存内存 BM25，消除每次 HTTP 请求全表重建；文档摄取成功、删除或版本回切时自动失效刷新。
- **独立持久化 Worker**（[worker.py](../src/atlasops/worker.py)）：`ATLASOPS_DISPATCHER_MODE=database` 时由独立进程轮询数据库 `queued` 任务，支持 `recover_stale_running_jobs` 找回异常中断的 `running` 任务。
- **DB ↔ Qdrant 一致性对账**（[reconciliation.py](../src/atlasops/reconciliation.py)）：
  - CLI：`python -m atlasops.reconciliation`（加 `--check-only` 仅巡检不修复）。
  - 管理员 API：`POST /api/v1/admin/reconcile`（自动删除 Qdrant 残留旧版本点位并补建缺失的当前版本向量）。

---

## 5. GitHub Actions CI

[.github/workflows/ci.yml](../.github/workflows/ci.yml) 在每次 `push` 和 `pull_request` 到 `main` 时自动执行：
1. `uv sync --frozen` & `uv lock --check`
2. `ruff check .`
3. `pytest -v`（含完整 Alembic 迁移回放）
4. `python -m atlasops.seed`
5. 150 题轻量回归门禁（强制要求 `forbidden_leak_count == 0`、`stale_leak_count == 0`、`Recall@5 >= 0.85`）
6. `node --check` 前端 JS 语法检查
