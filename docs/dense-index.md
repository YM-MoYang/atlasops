# Dense 索引设计

Day 6 将摄取完成的 child chunks 写入 Qdrant，同时保留 parent 指针、租户、ACL 和版本 payload，为 Day 7 的带权限检索提供输入。

## 组件

```text
SQLite/PostgreSQL child chunks
  |
  v
EmbeddingProvider
  |
  v
DenseIndexService
  |
  v
QdrantDenseIndex
  |
  v
Qdrant collection
```

### EmbeddingProvider

`embedding.py` 定义：

```python
class EmbeddingProvider(Protocol):
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...
```

开发/测试 fallback 是 `FeatureHashEmbedder`：

- 对英文 token、相邻词、中文单字和双字进行特征哈希。
- 输出固定维度 L2 归一化向量。
- 不下载模型、不依赖外部 API，结果完全确定。
- 它是开发与测试 fallback，不具备生产语义模型的同义改写能力。

生产部署应将该接口替换为 BGE、Qwen Embedding 或实际选定的云端适配器，而不修改索引服务。

Day 14 已实现 `SentenceTransformerEmbeddingProvider` 并安装本地 `BAAI/bge-m3`；API 与评测器可以通过配置切换到真实 1024 维模型。FeatureHash 与 `bge-m3` 的向量空间和维度均不兼容，切换模式后必须换用新 collection 并重新摄取全部文档，不能复用旧向量。真实模式的校准配置固定为 Dense `0.60`、Sparse `2.5`、RRF k=`60`、Dense/Sparse 权重 `0.5/1.0`。

## Qdrant collection

`QdrantDenseIndex` 负责：

- 创建 cosine Dense collection。
- 为 payload 字段建立索引配置。
- 批量 upsert。
- 按 revision 或逻辑文档删除。
- 清理同一逻辑文档的旧 revision。

Payload 字段：

| 字段 | 用途 |
|---|---|
| `tenant_id` | 强制租户隔离 |
| `acl_groups` | 检索时要求与用户组有交集 |
| `logical_document_id` | 文档级删除和聚合 |
| `revision_id` | 版本过滤和旧版本清理 |
| `chunk_id` | 返回精确引用 |
| `parent_chunk_id` | 检索 child 后展开 parent |
| `chunk_kind` | Day 6 只写 `child` |
| `ordinal` | 稳定排序 |
| `text` | 返回检索证据 |
| `page_start/page_end` | 页码引用 |
| `heading_path` | 章节上下文 |
| `is_current` | 当前版本判断 |
| `effective_from/effective_to` | 有效期过滤 |

Point ID 由 `tenant_id + revision_id + chunk_id` 确定性生成 UUID，避免 Qdrant 对非 UUID 字符串 ID 的限制。

## 单 revision 索引

`DenseIndexService.index_revision(tenant_id, revision_id)`：

1. 确认 revision 属于当前租户。
2. 只允许当前 revision 建立在线检索索引。
3. 查询 `chunk_kind=child` 的 chunks。
4. 读取 revision ACL。
5. 将标题路径与 child 正文组合后生成向量。
6. 删除同一逻辑文档中旧 revision 的 points。
7. 按 `batch_size` 分批 upsert。

parent 正文不直接生成 point，但 parent ID 保存在 child payload 中。

## 批量索引当前文档

`index_current_revisions(tenant_id)` 会联表查找已有 child chunks 的当前 revision，跳过尚未完成摄取的 queued、running 或 failed 文档，并逐个 revision 批次写入。

测试通过 SQLite、Qdrant local mode 和 100 个独立逻辑文档验证：

- 100 个当前文档最终产生 100 个 child points。
- 只索引 child，不重复索引 parent。
- 租户、ACL、parent 指针和版本 payload 正确保存。
- 旧 revision 在重新索引时被删除。

## 删除

- `delete_revision`：删除单个 revision 的全部 points。
- `delete_document`：删除逻辑文档所有 revision points。
- `delete_other_revisions`：新 current 索引前清理历史版本。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_embedding.py tests/test_dense_index.py -q
```

Qdrant local mode 会提示 payload indexes 只对真实 server 生效。这是预期行为；本地实现仍会保存完整 payload，真实 Qdrant 部署中索引配置生效。

## 当前限制

- `FeatureHashEmbedder` 仍是测试 fallback；真实质量应使用已经接入的 `SentenceTransformerEmbeddingProvider`。
- 安全 Top-k search 已在 Day 7 实现，见 `retrieval-api.md`。
- 尚未把索引步骤自动挂到 worker 成功回调；当前由索引服务显式调用，后续需要独立索引任务状态。
- 尚未建立 BM25/Sparse 索引。

