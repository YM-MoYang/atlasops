# Dense/Sparse Hybrid RRF

## 目标

Day 12 将 Dense 与 BM25 的候选统一融合：

```text
ACL-filtered Dense top N
          \
           -> weighted RRF -> dedupe -> current-revision recheck -> top K
          /
ACL-filtered Sparse top N
```

Dense 和 Sparse 仍然可以独立调用，Hybrid 只编排两者。

## RRF

对每个组件里的第 `rank` 名候选：

```text
contribution = weight / (rrf_k + rank)
```

rank 从 1 开始。同一 chunk 同时出现在两个组件时，分数相加：

```text
hybrid_score =
    dense_weight / (rrf_k + dense_rank)
  + sparse_weight / (rrf_k + sparse_rank)
```

默认：

```text
rrf_k = 60
dense_weight = 1.0
sparse_weight = 1.0
dense_candidate_limit = 20
sparse_candidate_limit = 20
```

## 配置

`.env.example` 支持：

```text
ATLASOPS_HYBRID_RRF_K=60
ATLASOPS_HYBRID_DENSE_WEIGHT=1.0
ATLASOPS_HYBRID_SPARSE_WEIGHT=1.0
ATLASOPS_HYBRID_DENSE_LIMIT=20
ATLASOPS_HYBRID_SPARSE_LIMIT=20
```

一项权重为 0 时，对应检索器不会被查询；两项都为 0 会被配置校验拒绝。

## 去重与预算

- 每个组件先按自己的 candidate limit 召回。
- 相同 `chunk_id` 只保留一个 Hybrid 候选。
- 保留两个组件的 rank 和 raw score 作为 `component_scores`。
- 最终只返回 `top_k`。
- 排序相同时按 chunk ID 稳定排序。

## 版本过滤

融合前会从数据库批量查询候选 revision，并只保留：

- revision 属于当前租户。
- revision 当前仍为 `is_current=true`。

候选来自 Dense/Sparse 安全检索，因此在进入 RRF 前已经满足 ACL、child 和有效期条件；Hybrid 的 current revision 复核是对陈旧索引的额外保护。

## API

```text
POST /api/v1/retrieval/hybrid/search
```

请求：

```json
{
  "query": "payment API 502 rollback",
  "top_k": 5
}
```

响应中的 `retriever` 为 `hybrid`，每条命中包含：

```json
{
  "component_scores": [
    {"retriever": "dense", "rank": 2, "raw_score": 0.73},
    {"retriever": "sparse", "rank": 1, "raw_score": 8.41}
  ]
}
```

## 测试

`tests/test_hybrid.py` 验证：

- 加权 RRF 数值。
- Dense/Sparse 同一 chunk 去重并累加贡献。
- 最终 top_k。
- candidate limit 传递。
- weight=0 时不调用对应组件。
- 非 current revision 被融合层再次过滤。
- 非法 RRF 配置被拒绝。
- Hybrid HTTP API 返回 `component_scores`。

## 当前限制

- 尚未实现 reranker。
- 权重和 candidate limit 目前由手工配置，需要用更大评测集调参。
- Hybrid 服务进行候选查询，内存 Sparse 索引仍是开发基线。
- 尚未建立 Dense/Sparse/Hybrid 的正式离线对照报告。

