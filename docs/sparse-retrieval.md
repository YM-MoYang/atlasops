# BM25 Sparse 检索

## 目标

Day 11 增加独立于 Dense 的 BM25 检索路径，并复用统一的 `RetrievalCandidate` 数据结构，为 Day 12 RRF 融合提供输入。

```text
Database child + parent chunks + ACL
  |
  v
SparseIndexService
  |
  v
BM25SparseIndex (in memory)
  |
  v
SparseRetrievalService
  |
  v
tuple[RetrievalCandidate]
```

## 统一候选模型

`RetrievalCandidate` 同时也是 Dense 使用的 `RetrievedChunk` 类型：

```text
chunk_id
parent_chunk_id
logical_document_id
revision_id
score
text
parent_text
page_start/page_end
heading_path
retriever = "dense" | "sparse"
```

Dense 和 Sparse 可以独立评分，但返回同构候选，便于下一阶段实现 RRF。

## 分词

`tokenize_for_bm25` 处理：

- 小写英文单词、数字和错误码，例如 `payment`、`502`。
- 带 `-`、`_`、`.` 的技术标识。
- 少量英文停用词。
- 中文单字和中文双字。

例如：

```text
Payment API 502 故障回滚
-> payment, api, 502, 故, 障, 回, 滚, 故障, 回滚
```

## BM25

实现参数：

```text
k1 = 1.5
b = 0.75
```

对每个查询：

1. 先按 `RetrievalScope` 选择当前租户、ACL、current revision 和有效期内的文档。
2. 只在这组可见文档上计算 N、平均长度和文档频率。
3. 计算 TF、IDF 和长度归一化 BM25 分数。
4. 过滤零分文档。
5. 按分数降序、chunk ID 稳定排序。

在应用过滤前先计算 IDF 会让无权语料参与统计，产生侧信道风险；当前实现只对可见候选计算统计量。

## 索引构建

`SparseIndexService`：

- 读取当前 revision。
- 只读取 `chunk_kind=child`。
- 读取真实 parent 和 revision ACL。
- 将标题路径与 child 正文一起分词。
- 新 revision 索引前清理旧 revision。
- 支持按 revision 或逻辑文档删除。

## 独立 API

Dense：

```text
POST /api/v1/retrieval/search
```

Sparse：

```text
POST /api/v1/retrieval/sparse/search
```

两者使用相同请求体：

```json
{
  "query": "payment API 502 rollback",
  "top_k": 5
}
```

响应中的每条命中包含 `retriever`：

```text
dense
sparse
```

## 安全行为

Sparse 与 Dense 一样拒绝：

- 其他租户文档。
- ACL 无交集文档。
- 非当前 revision。
- 未生效或已过期文档。
- 非 child 的 parent 重复命中。

越权文档不会参与 BM25 候选或 IDF 统计。

## 测试

`tests/test_sparse.py` 验证：

- 精确词项可以命中并保留 parent 上下文。
- BM25 分数与排序。
- Dense 和 Sparse 可以独立运行。
- 两者返回同一个 `RetrievalCandidate` 类型，仅 `retriever` 区分。
- 跨租户、ACL 和过期文档在打分前被排除。
- 新 revision 会清理旧 revision。
- Sparse HTTP API。
- 英文、数字错误码和中文 bigram 分词。

## 当前限制

- 当前 BM25 索引保存在进程内存中，是 Day 11 的可测试基线。
- 进程重启后需要从数据库重建，尚未接入持久化倒排索引或 Qdrant sparse vectors。
- Dense/Sparse RRF 已在 Day 12 实现，见 `hybrid-rrf.md`。
- Cross-Encoder 适配器与重排见 `reranking.md`。

