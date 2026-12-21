# 首周安全与数据基础验收报告

## 范围

Day 1～7 完成了从工程初始化到安全 Dense 检索的基础链路：

1. 工程骨架、FastAPI 健康接口和代码规范。
2. 双租户种子语料、用户组和 30 道评测题。
3. SQLAlchemy 九表模型与 Alembic 迁移。
4. Markdown/TXT/PDF 上传解析、SHA-256 去重和对象存储。
5. 异步摄取任务、失败重试和父子块切分。
6. Dense Embedding、Qdrant 批量索引和删除。
7. ACL 前置过滤、Dense Top-k 与 parent 上下文展开。

## 安全控制

### 身份与租户

- 服务端使用冻结的 `UserContext`。
- 数据库复合外键绑定租户内用户和文档。
- 上传者只能分配自己上下文拥有的 ACL 组。

### 文档版本

- 每个逻辑文档只有一个 current revision。
- 部分唯一索引保证数据库约束。
- 新上传内容自动把旧 current 转成历史版本。
- 非当前 revision 不能建立在线 Dense 索引。
  - Qdrant 只索引 child，并保留 parent 指针。
  - 新 revision 索引前清理旧 revision points。

### 检索权限

Qdrant 查询前强制：

```text
tenant_id
+ chunk_kind=child
+ is_current=true
+ acl_groups 与用户组相交
+ effective_from/effective_to
```

命中后数据库再次复核 revision、ACL、chunk 和 parent 关系。

### 内容处理

- 文档路径不能越出种子目录或存储根目录。
- 文件上限 20 MB。
- 只允许 Markdown、TXT 和文本型 PDF。
- checksum 在租户内唯一。
- 对象使用内容寻址路径并原子写入。

## 自动化验收

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\alembic.exe check
```

预期结果：

- 48 个测试通过。
- Ruff 无错误。
- Alembic 无模型漂移。
- SQLite 从空库迁移到第三版迁移。
- PostgreSQL 离线 DDL 可生成。
- 100 个当前文档可以在 Qdrant local mode 完成索引。

## 越权测试结果

| 场景 | 预期 | 结果 |
|---|---|---:|
| 跨租户同内容检索 | 只返回当前租户 | 通过 |
| 无 finance 组检索财务文档 | 0 个敏感命中 | 通过 |
| 用户组为空 | 直接返回空结果 | 由服务保护 |
| 过期文档 | 查询前过滤 | 通过 |
| 无关问题 | `no_evidence` | 通过 |
| 命中后 parent 跨 revision | 丢弃命中 | 二次复核 |

## 当前缺口

- 开发身份头仍需替换为真实认证。
- FeatureHash Embedder 只是词法 fallback。
- FastAPI BackgroundTasks 不是持久任务队列。
- 尚无 BM25、RRF、Reranker 和最终答案生成。
- Qdrant local mode 的 payload indexes 只用于测试，生产必须使用真实 Qdrant server。
- 尚未连接真实 PostgreSQL 和 Qdrant server 执行部署级测试。

