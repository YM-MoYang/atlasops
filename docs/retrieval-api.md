# 安全 Dense 检索

## 接口

```text
POST /api/v1/retrieval/search
```

开发期请求头：

```text
X-Atlas-Tenant-Id: tenant-a
X-Atlas-User-Id: user-1
X-Atlas-Groups: all,ops
```

请求：

```json
{
  "query": "Rollback payment API after 502 errors",
  "top_k": 5
}
```

响应中的每个命中同时返回 child 检索文本和 parent 上下文：

```json
{
  "query": "...",
  "status": "ok",
  "hits": [
    {
      "chunk_id": "rev:1",
      "parent_chunk_id": "rev:0",
      "logical_document_id": "payment-runbook",
      "revision_id": "rev",
      "score": 0.82,
      "text": "命中的 child",
      "parent_text": "用于回答和扩展上下文的 parent",
      "page_start": 2,
      "page_end": 2,
      "heading_path": ["Payment Runbook"]
    }
  ]
}
```

没有超过阈值的命中时返回：

```json
{
  "query": "...",
  "status": "no_evidence",
  "hits": []
}
```

## Qdrant 查询前过滤

查询的 `must` 条件：

1. `tenant_id == 当前租户`。
2. `chunk_kind == "child"`。
3. `is_current == true`。
4. `acl_groups` 与当前用户组有交集。
5. `effective_from` 为空或早于等于当前时间。
6. `effective_to` 为空或晚于当前时间。

这些条件属于 Qdrant query filter，不是召回后的应用层过滤。

如果用户没有任何组，服务直接返回空结果，不查询敏感集合。

## 数据库二次复核

即使 Qdrant payload 被错误写入，服务仍会对每个命中复核：

- revision 是否属于当前租户。
- revision 是否当前有效。
- ACL 组是否与认证上下文相交。
- chunk 是否属于该 revision 且类型为 child。
- parent 是否存在、同租户、同 revision 且类型为 parent。

任何一步失败都会丢弃该命中。这是 ACL 查询前过滤后的 defense in depth。

## 分数与无答案

`DenseRetrievalService.min_score` 默认 0.15，可由
`ATLASOPS_MIN_RETRIEVAL_SCORE` 调整。

当前 `FeatureHashEmbedder` 是词法 fallback，因此阈值只能用于开发基线，不能代表生产语义模型的最佳阈值。后续评测必须根据真实 Embedding 和验证集校准。

## 测试覆盖

`tests/test_retrieval.py` 验证：

- 同一内容同时存在于两个租户时，只返回当前租户。
- 命中 child 后正确读取 parent 内容、页码和标题路径。
- 缺少 finance 组时无法获得财务文档，越权泄露为 0。
- 已过期文档在 Qdrant 阶段被过滤。
- 无关问题返回 `no_evidence`。
- HTTP API 返回结构化命中。

## 当前限制

- 只完成 Dense Top-k，不包含 BM25 或 RRF。
- `no_evidence` 目前由向量阈值产生，还不是独立证据充分性模型。
- 未生成自然语言答案和引用校验，这属于后续 Day 8。
- 开发期身份头不能用于生产。

