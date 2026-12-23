# AtlasOps 系统架构

![AtlasOps v1.0.0 架构图](architecture.svg)

## 目标

构建一个支持多租户、可引用溯源、可评测、可审计的企业 RAG 知识库。第一版聚焦研发运维场景，使用公开技术文档和模拟企业制度复刻数据权限、版本冲突和引用校验等真实约束。

## 核心链路

```text
Web UI / API client
  -> FastAPI REST + SSE
  -> trusted tenant/user/groups context
  -> deterministic conversation resolver
  -> rule-based multi-hop planner
  -> tenant + ACL + current + effective-date pre-filter
  -> bge-m3 Dense (Qdrant) + BM25 Sparse
  -> weighted RRF
  -> bge-reranker-base Cross-Encoder
  -> chunk dedupe + fused evidence + stale-version rejection
  -> grounded evidence pack
  -> citation source/quote/span validation
  -> structured answer + evidence + stage trace
```

## 离线摄取

```text
Upload / revision
  -> ACL group validation
  -> SHA256 dedupe
  -> content-addressed object storage
  -> queued ingestion job
  -> Markdown / TXT / text-PDF parsing
  -> parent-child chunking
  -> current-revision gate
  -> atomic Dense replacement (old revision points removed)
  -> succeeded / failed + retry + duration

Delete / activate revision
  -> tenant_admin + matching document ACL
  -> DB + Qdrant + object-store consistency
  -> late stale ingestion jobs cannot republish old revisions
```

## 权限边界

- `tenant_id`、用户组和角色由认证服务注入。
- 检索请求必须包含租户和用户组过滤条件。
- 模型不能修改租户和用户组等安全上下文。
- 管理员权限不会隐式绕过文档 ACL。

## 引用契约

每条引用使用 `source_id`、逻辑文档 ID、版本 ID、chunk ID 和页码定位。生成结果中的引用编号必须来自本次证据包，否则拒绝该回答。

## 可观测性

- SSE 事件：`trace -> token -> answer -> done`，失败为 `error -> done(failed)`。
- Trace 阶段：retrieval、evidence_pack、generation、citation_validation、total。
- 摄取任务返回 status、attempts、error_message、起止时间和 duration_ms。
- UI 展示回答阶段耗时、证据侧栏、引用跳转、上传进度与失败重试。

## 第一版非目标

- 外部系统写操作和流程执行。
- 任意代码执行或远程命令调用。
- 邮件与工单系统集成。
- 自主规划、工具循环和无人确认的业务操作。
- 用大模型自评分代替人工和规则验证。

