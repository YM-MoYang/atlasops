# 文档上传、异步摄取与父子块

当前上传接口只负责登记项目和排队任务。解析、父子切分与 chunk 写入由独立 `IngestionWorker` 完成。

## 接口

```text
POST /api/v1/documents/uploads
GET  /api/v1/ingestion-jobs/{job_id}
POST /api/v1/ingestion-jobs/{job_id}/retry
```

当前开发身份通过以下请求头传入：

```text
X-Atlas-Tenant-Id
X-Atlas-User-Id
X-Atlas-Groups: all,ops
X-Atlas-Role: employee
```

这些请求头只用于本地开发。上线前必须由 OIDC/API Gateway 验证身份。

### 上传字段

| 字段 | 说明 |
|---|---|
| `file` | `.md`、`.markdown`、`.txt` 或 `.pdf` |
| `logical_document_id` | 跨版本稳定的逻辑文档 ID |
| `title` | 文档标题 |
| `acl_groups` | 逗号分隔的 ACL 组 |

上传者只能分配自己上下文拥有的组。文件后缀在入队前检查，内容和文本层在 worker 中检查。

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/v1/documents/uploads `
  -H "X-Atlas-Tenant-Id: tenant-acme" `
  -H "X-Atlas-User-Id: acme-ops-1" `
  -H "X-Atlas-Groups: all,ops,payments" `
  -F "file=@data/seed/corpus/acme/payment-502-playbook.md" `
  -F "logical_document_id=acme-payment-502" `
  -F "title=Payment API 502 Playbook" `
  -F "acl_groups=ops,payments"
```

首次上传返回 201：

```json
{
  "revision_id": "rev_...",
  "job_id": "job_...",
  "checksum": "64 位 SHA-256",
  "deduplicated": false,
  "chunk_count": 0,
  "parent_count": 0,
  "child_count": 0,
  "media_type": "text/markdown",
  "status": "queued"
}
```

同一租户重复上传返回 200，复用已有 revision 和 job，并返回其当前状态及已有 chunk 数量。

## 上传与 worker 分工

```text
上传请求
  -> 大小与后缀检查
  -> 租户和 ACL 检查
  -> SHA-256 去重
  -> 原始文件内容寻址保存
  -> 新 current revision
  -> queued ingestion job
  -> commit + enqueue(job_id)

Worker
  -> queued/running
  -> 从 ObjectStore 读取原始字节
  -> Markdown/TXT/PDF 解析
  -> ParentChildChunker 父子切分
  -> 写 parent chunks 并 flush
  -> 写 child chunks，关联 parent_chunk_id
  -> 若 revision 仍为 current，则替换 Dense 中该逻辑文档的索引
  -> succeeded / failed
```

失败信息写入 `ingestion_jobs.error_message`，尝试次数增加。失败任务可以通过 retry 接口重新变为 queued。

## 父子块

`ParentChildChunker` 使用估算 Token 数控制上下文：

- parent 默认目标 800 tokens。
- child 默认目标 200 tokens。
- 标题路径变化会开始新的 parent。
- 超长文本会先按预算切开，再生成父子块。
- child 通过 `parent_chunk_id` 指向 parent。
- parent 保存合并上下文和页码范围。
- child 保留原始页码和标题路径。

当前切分器是可解释的规则实现，不依赖外部 tokenizer。Day 6 的 Dense 索引可同时保存 child 和 parent，先检索 child，再按 `parent_chunk_id` 扩展上下文。

## 解析器

- Markdown：识别标题层级，保留 `heading_path`。
- TXT：UTF-8 解码，按空行分段。
- PDF：pypdf 提取文本层，保存实际页码。
- 加密 PDF 和无文本层扫描件会失败；OCR 不在当前范围。

## 对象存储抽象

`ObjectStore` 协议定义 `put` 和 `get`。当前实现 `LocalObjectStore` 使用：

```text
<root>/<tenant-id>/<checksum 前两位>/<checksum>.<suffix>
```

根目录由 `ATLASOPS_STORAGE_DIR` 配置，默认 `local/storage`。后续可替换为 MinIO/S3 而不修改 worker。

## 调度抽象

`JobDispatcher.enqueue(job_id)` 隔离 HTTP 层和队列实现。当前 `BackgroundJobDispatcher` 使用 FastAPI BackgroundTasks：

- 适合单进程开发与测试。
- 不能提供跨重启持久化、重试退避或分布式消费保障。
- 后续可替换为 Celery、Dramatiq 或 Arq，无需修改 UploadService 和 IngestionWorker。

## 任务状态

```text
queued -> running -> succeeded
                  -> failed -> queued (manual retry) -> running
```

`GET /api/v1/ingestion-jobs/{job_id}` 返回状态、attempts、错误和起止时间。错误任务只能重试，成功任务重复 retry 返回 409。

任务响应同时包含 `duration_ms`：worker 已开始且已结束时返回毫秒耗时，queued、running 或 retry 后尚未执行时为 `null`。失败原因由 `error_message` 返回，上传 UI 会显示并提供重试入口。

## 生命周期与一致性

摄取成功发布、旧任务防覆盖、管理员删除和历史版本回切见 `security-consistency.md`：

```text
DELETE /api/v1/documents/{logical_document_id}
POST   /api/v1/documents/{logical_document_id}/revisions/{revision_id}/activate
```

## 当前限制

- FastAPI BackgroundTasks 是开发期调度器，不是持久任务队列。
- PDF 不支持 OCR。
- 当前开发身份头不能用于真实部署。
- 尚无任务列表、自动指数退避重试和队列监控。

