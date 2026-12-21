# AtlasOps 数据库模型

## 目标

数据库层把种子数据中的租户、用户组、逻辑文档、文档 revision、ACL、chunk 和摄取任务落成可约束的持久化结构。生产目标为 PostgreSQL，自动化测试使用 SQLite 验证关系和迁移行为。

## 表关系

```text
tenants
├── tenant_groups
├── users
│   └── user_group_memberships
└── documents
    └── document_revisions
        ├── revision_acl_groups
        ├── document_chunks
        └── ingestion_jobs
```

## 核心表

| 表 | 主键 | 作用 |
|---|---|---|
| `tenants` | `tenant_id` | 租户边界 |
| `tenant_groups` | `(tenant_id, group_name)` | 租户声明合法组 |
| `users` | `(tenant_id, user_id)` | 租户内用户 |
| `user_group_memberships` | `(tenant_id, user_id, group_name)` | 用户组 |
| `documents` | `(tenant_id, logical_document_id)` | 跨版本稳定逻辑文档 |
| `document_revisions` | `revision_id` | 文档具体版本 |
| `revision_acl_groups` | `(tenant_id, revision_id, group_name)` | revision ACL |
| `document_chunks` | `chunk_id` | 父子文本块 |
| `ingestion_jobs` | `job_id` | 解析和索引任务 |

## 关键约束

### 三种文档标识

- `logical_document_id` 表示同一份制度或文档。
- `revision_id` 表示具体版本和内容快照。
- `chunk_id` 表示可检索、可引用的文本片段。

### 当前版本唯一

`document_revisions` 上有 `(tenant_id, checksum)` 唯一约束，以及部分唯一索引：

```sql
CREATE UNIQUE INDEX uq_document_revisions_current
ON document_revisions (tenant_id, logical_document_id)
WHERE is_current;
```

同一租户的同一逻辑文档只能有一个当前 revision，但可以保留任意数量的历史 revision。

### 租户一致性

用户组、文档 revision ACL、文档 chunk 和摄取任务都通过复合外键关联租户内的父记录，防止跨租户引用。

### 文本块

`document_chunks` 记录：

- revision 和顺序号。
- 正文、token 数量和页码范围。
- `chunk_kind`：`parent` 或 `child`。
- JSON 标题路径。
- 可选的 `parent_chunk_id`。

同一 revision 的 ordinal 必须唯一，页码结束不能早于开始。

### 摄取任务

`ingestion_jobs` 使用字符串枚举：

```text
queued -> running -> succeeded | failed
```

任务记录尝试次数、错误和开始/结束时间。数据库约束尝试次数不能为负。

## Alembic 迁移

配置文件是 `alembic.ini`，环境入口是 `migrations/env.py`。

首个迁移：

```text
migrations/versions/ca25e125ae7a_initial_document_model.py
```

第二个迁移为 `migrations/versions/bfd9b3f6de5e_deduplicate_content_per_tenant.py`，增加租户内 checksum 唯一约束。

第三个迁移为 `migrations/versions/5bf6d13fda4a_add_parent_child_chunk_kind.py`，增加父子块类型及约束。

升级默认 PostgreSQL 数据库：

```powershell
$env:ATLASOPS_DATABASE_URL = "postgresql+psycopg://atlasops:atlasops@localhost:5432/atlasops"
.\.venv\Scripts\alembic.exe upgrade head
```

检查模型和迁移是否存在漂移：

```powershell
.\.venv\Scripts\alembic.exe check
```

生成 PostgreSQL 离线 SQL：

```powershell
Remove-Item Env:ATLASOPS_DATABASE_URL -ErrorAction SilentlyContinue
.\.venv\Scripts\alembic.exe upgrade head --sql
```

## 测试覆盖

`tests/test_database.py` 验证：

- 首个迁移可以创建全部 9 张业务表。
- 租户、用户组、文档、ACL、父子 chunk 和任务可以完整写入和查询。
- 同一逻辑文档不能出现两个当前 revision。
- 非当前 revision 可以保留。
- 引用未声明的租户组会被外键拒绝。

SQLite 用于快速集成测试；PostgreSQL 离线 DDL 已检查布尔默认值和部分唯一索引语法。当前还没有连接真实 PostgreSQL 实例。

