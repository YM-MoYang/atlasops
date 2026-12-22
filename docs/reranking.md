# Cross-Encoder 重排与阈值对照

> Day 14 更新：已安装真实 `BAAI/bge-reranker-base`。真实模型在 100 题上的完整结果见 `week2-report.md`；本文保留 Day 13 词法 fallback 的对照记录。

## 架构

```text
Hybrid RRF candidates (default up to 20)
  |
  v
RerankerProvider.score(query, documents)
  |
  v
score threshold -> per-document diversity -> top_k
```

每条重排后候选状态：

```text
retriever = "reranked"
score = reranker score
original_score = Hybrid RRF score
rerank_score = reranker score
component_scores = Dense/Sparse rank contributions
```

parent 文本已在候选阶段保留；Cross-Encoder 对 `heading_path + child text` 打分，命中后仍返回 parent 上下文。

## Reranker 适配器

### Lexical fallback

`LexicalCrossEncoderReranker` 是可复现的本地 fallback：

```text
score = min(1, 0.75 * query token coverage + 0.25 * exact phrase bonus)
```

它明确模拟 query/document 联合打分接口，但不是 Transformer Cross-Encoder，不能代表真实语义重排质量。

### Sentence Transformers adapter

`SentenceTransformersCrossEncoderReranker` 延迟加载真实模型：

```python
CrossEncoder(model_name, max_length=max_length)
```

配置：

```text
ATLASOPS_RERANKER_MODE=sentence_transformers
ATLASOPS_RERANKER_MODEL=BAAI/bge-reranker-base
ATLASOPS_RERANKER_BATCH_SIZE=16
ATLASOPS_RERANKER_MAX_LENGTH=512
ATLASOPS_RERANK_MIN_SCORE=0.0
```

Day 13 当时没有模型缓存，因此当日数字来自词法 fallback。Day 14 已安装 GPU PyTorch、真实依赖和模型缓存；选择真实模式但依赖缺失时仍会给出明确配置错误。真实 Cross-Encoder 使用原始 logits，安全过滤已由上游 Dense/Sparse 阈值完成，因此真实模式校准阈值为 `0.0`；词法 fallback 保留 `0.05` 默认值。

## 候选预算与阈值

```text
ATLASOPS_RERANK_CANDIDATE_LIMIT=20
ATLASOPS_RERANK_MIN_SCORE=0.05
ATLASOPS_RERANK_MAX_PER_DOCUMENT=2
```

处理规则：

1. 向 Hybrid 请求最多 `candidate_limit` 个候选。
2. 逐个计算 reranker score。
3. 丢弃低于 `minimum_score` 的候选。
4. 每个逻辑文档最多保留 `max_per_logical_document` 个。
5. 按 rerank score 降序、chunk ID 稳定排序。
6. 返回最终 `top_k`。

## API

```text
POST /api/v1/retrieval/hybrid-rerank/search
```

请求与其它检索接口相同。

## 四模式对照

同一 30 题种子集，`top_k=5`：

```text
Dense min_score = 0.25
Sparse min_score = 3.0
Hybrid = Dense + Sparse RRF
Rerank min_score = 0.05
```

| 模式 | Recall@5 | nDCG@5 | MRR | 可回答回答率 | 误拒率 | 无答案拒答 | 权限拒答 | 不可回答误答 | Leak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Dense | 0.31 | 0.32 | 0.33 | 0.48 | 0.52 | 1.00 | 1.00 | 0.00 | 0 |
| Sparse | 0.86 | 0.87 | 0.91 | 0.95 | 0.05 | 1.00 | 1.00 | 0.00 | 0 |
| Hybrid | 0.86 | 0.85 | 0.88 | 0.95 | 0.05 | 1.00 | 1.00 | 0.00 | 0 |
| Hybrid+Rerank | 0.86 | 0.86 | 0.88 | 0.95 | 0.05 | 1.00 | 1.00 | 0.00 | 0 |

本地延迟仅用于相对观察：

| 模式 | p50 | p95 | Citation Gold Precision |
|---|---:|---:|---:|
| Dense | 3.85 ms | 8.20 ms | 0.70 |
| Sparse | 0.24 ms | 0.56 ms | 0.95 |
| Hybrid | 8.85 ms | 16.92 ms | 0.90 |
| Hybrid+Rerank | 9.13 ms | 18.93 ms | 0.90 |

结论：

- Sparse 在词法 fallback 场景最匹配当前合成语料。
- Hybrid 保持安全性与高召回，但比 Sparse 更慢。
- 当前词法 reranker 仅将 nDCG@5 从约 0.85 提高到约 0.86，增益有限且增加延迟。
- 不应据此宣称真实 Cross-Encoder 无效；需要在真实语义 Embedding 和可下载模型上重新实验。

## 阈值扫描

### BM25

| Sparse min | Recall@5 | 回答率 | 无答案拒答 | 权限拒答 | 误答 |
|---:|---:|---:|---:|---:|---:|
| 0.0 | 1.00 | 1.00 | 0.25 | 0.00 | 0.89 |
| 1.0 | 1.00 | 1.00 | 0.50 | 1.00 | 0.22 |
| 2.0 | 0.93 | 1.00 | 0.75 | 1.00 | 0.11 |
| 3.0 | 0.86 | 0.95 | 1.00 | 1.00 | 0.00 |
| 4.0 | 0.59 | 0.71 | 1.00 | 1.00 | 0.00 |

### Rerank

在 Sparse=3.0 时：

| Rerank min | Recall@5 | nDCG@5 | 回答率 | 不可回答误答 |
|---:|---:|---:|---:|---:|
| 0.05 | 0.86 | 0.86 | 0.95 | 0.00 |
| 0.15 | 0.83 | 0.84 | 0.95 | 0.00 |
| 0.25 | 0.81 | 0.81 | 0.91 | 0.00 |
| 0.35 | 0.57 | 0.57 | 0.57 | 0.00 |

选择 0.05 作为 fallback 基线，因为它是保持最高召回的零误答点。

## 当前限制

- Day 13 的表格属于 fallback 实测；真实模型结果见第二周报告。
- 30 题合成集过小，不能用于最终超参数泛化。
- 尚无真实语义 Embedding，Dense 指标明显偏低。
- 后续需要在真实模型服务上重复对照，并扩展到 100 题以上。

