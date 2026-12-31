# AtlasOps v1.3.0

AtlasOps v1.3.0 完成了生产级基础设施、性能缓存、一致性对账、安全审计与持续集成升级。

## Highlights

- **安全与合规升级**：
  - [api/auth.py](../src/atlasops/api/auth.py)：新增零外部依赖 RFC 7519 **HS256 Bearer JWT** 生产鉴权模式（`ATLASOPS_AUTH_MODE=jwt|hybrid|dev_headers`，支持签发、验签、`exp`/`iss` 校验与生产环境禁止回退开发头）。
  - [db/models.py](../src/atlasops/db/models.py) & 迁移 `8c2a9f41e01b`：新增 `audit_logs` 不可变租户审计表（不随文档/租户级联删除），在上传、删除、版本回切与对账链路留痕，并提供管理员查询端点 `GET /api/v1/admin/audit-events`。
  - [rate_limit.py](../src/atlasops/rate_limit.py)：新增按 `(tenant_id, user_id, scope)` 滑动窗口限流器（`ATLASOPS_RATE_LIMIT_RPM`，超限返回 HTTP `429` + `Retry-After`）。
- **检索性能与索引一致性**：
  - [sparse_cache.py](../src/atlasops/sparse_cache.py)：新增基于当前生效版本指纹的 BM25 稀疏索引缓存，消除每次 HTTP 请求全表重建，并在文档摄取/删除/回切时自动失效。
  - [reconciliation.py](../src/atlasops/reconciliation.py)：新增 DB ↔ Qdrant 一致性对账与自动修复工具（CLI `python -m atlasops.reconciliation` + 管理员接口 `POST /api/v1/admin/reconcile`），自动清理 Qdrant 残留旧版本点位并补建缺失向量。
- **持久化 Worker 与可观测性**：
  - [worker.py](../src/atlasops/worker.py)：新增独立持久化摄取 Worker（`python -m atlasops.worker`）与 `DatabaseJobDispatcher` 模式，支持异常中断 `running` 任务超时恢复。
  - [main.py](../src/atlasops/main.py) & [metrics.py](../src/atlasops/metrics.py)：新增 `/readyz` 数据库/Qdrant 就绪探针与 `/metrics` Prometheus 文本格式指标端点。
- **容器化编排与 GitHub Actions CI**：
  - 新增 [Dockerfile](../Dockerfile)、[.dockerignore](../.dockerignore)、[docker-compose.yml](../docker-compose.yml)（`postgres` + `qdrant` + `redis` + `migrate` + `api` + `worker`）与 [docs/production-deployment.md](production-deployment.md)。
  - 新增 [.github/workflows/ci.yml](../.github/workflows/ci.yml)：自动化执行 `uv lock --check`、`ruff`、`pytest`（含 Alembic 迁移回放）、`atlasops.seed`、150 题零泄露回归门禁与前端 JS 语法检查。

## Verified Baseline

- `139 passed`（含 7 项 Sprint 3 生产基础设施/安全测试与完整 Alembic 迁移回放）
- `ruff check .` 零错误、`node --check` 零错误、`uv lock --check --offline` 通过
- **如实边界**：Docker Compose 编排与迁移脚本已完成结构与单测验证；因开发机未安装 Docker Desktop，尚未在该机执行多容器高并发压测。

## Documentation

- [Production Deployment & Security Guide](production-deployment.md)
- [Public Benchmarks Report](public-benchmarks.md)
- [Real LLM Evaluation](llm-evaluation.md)
- [Red-Team Security Report](redteam-report.md)
- [Changelog](../CHANGELOG.md)
