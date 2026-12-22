# AtlasOps 系统架构

## 目标

构建一个支持多租户、可引用溯源、可评测、可审计的企业 RAG 知识库。第一版聚焦研发运维场景，使用公开技术文档和模拟企业制度复刻数据权限、版本冲突和引用校验等真实约束。

## 核心链路

```text
Web UI
  |
FastAPI API / SSE
  |
Auth + Tenant + RBAC
  |
Query Analysis / deterministic multi-hop routes
  |
Hybrid Retrieval
  |
Cross-Encoder Rerank
  |
Route deduplication + evidence groups
  |
Grounded Generation
  |
Citation Validation
  |
Answer + Trace
```

## 离线摄取

```text
Upload
  -> SHA256 dedupe
  -> Object storage
  -> Parse / OCR / cleaning
  -> Parent-child chunking
  -> Metadata and ACL extraction
  -> Dense and sparse indexing
  -> Atomic publish
```

## 权限边界

- `tenant_id`、用户组和角色由认证服务注入。
- 检索请求必须包含租户和用户组过滤条件。
- 模型不能修改租户和用户组等安全上下文。
- 管理员权限不会隐式绕过文档 ACL。

## 引用契约

每条引用使用 `source_id`、逻辑文档 ID、版本 ID、chunk ID 和页码定位。生成结果中的引用编号必须来自本次证据包，否则拒绝该回答。

## 第一版非目标

- 外部系统写操作和流程执行。
- 任意代码执行或远程命令调用。
- 邮件与工单系统集成。
- 自主规划、工具循环和无人确认的业务操作。
- 用大模型自评分代替人工和规则验证。

