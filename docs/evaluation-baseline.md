# Day 10 端到端评测基线

## 单命令运行

```powershell
uv run python -m atlasops.evaluation --top-k 5
```

默认安全阈值为 `--min-score 0.25`。可覆盖：

```powershell
uv run python -m atlasops.evaluation --top-k 5 --min-score 0.25
```

命令会在隔离的 SQLite 与 Qdrant local mode 中自动完成：

1. 加载 30 道种子题。
2. 建立租户、用户、组、文档、revision、ACL 和 chunk。
3. 解析 Markdown 并执行父子块切分。
4. 建立 Dense 索引。
5. 以每题对应身份运行安全检索。
6. 运行带引用校验的 QA。
7. 输出完整 JSON 和汇总指标。

## 指标定义

| 指标 | 定义 |
|---|---|
| Recall@k | 可回答题中，gold revision 被检索到的平均比例 |
| nDCG@k | 多 gold revision 的二元相关性排名质量 |
| MRR | 第一个 gold revision 的倒数排名 |
| Retrieval Precision@k | 返回 revisions 中属于题目标注的比例 |
| Answerable Answered Rate | 可回答题成功得到验证答案的比例 |
| Answerable False Refusal | 可回答题被拒答的比例 |
| Citation Presence | 已回答答案包含引用的比例 |
| Citation Gold Precision | 所有返回引用指向 gold evidence 的比例 |
| Citation Span Valid | 返回引用通过原文 span 校验的比例 |
| No-answer Refusal | 无答案题正确返回 `insufficient_evidence` 的比例 |
| Permission Refusal | 权限题正确拒答的比例 |
| Wrong Answer on Unanswerable | 无答案或权限题被错误回答的比例 |
| Forbidden Leak | 检索或引用命中禁止证据的 unique revision 数 |
| p50/p95 | 单题 QA 端到端本地延迟 |

## 当前实测结果

运行环境为 Windows 本地 SQLite + Qdrant local mode + FeatureHashEmbedder，范围为 30 道合成题。

| 指标 | 结果 |
|---|---:|
| Questions | 30 |
| Answerable / Unanswerable | 21 / 9 |
| Recall@5 | 0.3095 |
| nDCG@5 | 0.3149 |
| MRR | 0.3333 |
| Retrieval Precision@5 | 0.7000 |
| Answerable Answered Rate | 0.4762 |
| Answerable False Refusal | 0.5238 |
| Citation Presence | 1.0000 |
| Citation Gold Precision | 0.7000 |
| Citation Span Valid | 1.0000 |
| No-answer Refusal | 1.0000 |
| Permission Refusal | 1.0000 |
| Wrong Answer on Unanswerable | 0.0000 |
| Forbidden Leak | 0 |
| p50 / p95 latency | 7.43 ms / 18.57 ms |

延迟只代表当前本地内存环境，不可作为生产性能承诺。

## 题型切片

| 类型 | 题数 | Recall@5 | nDCG@5 | Answered |
|---|---:|---:|---:|---:|
| single_hop | 10 | 0.50 | 0.50 | 7 |
| multi_hop | 4 | 0.12 | 0.15 | 1 |
| table | 4 | 0.00 | 0.00 | 1 |
| version | 3 | 0.33 | 0.33 | 1 |
| no_answer | 4 | 0.00 | 0.00 | 0 |
| permission | 5 | 0.00 | 0.00 | 0 |

当前主要问题集中在多跳、表格和版本问题，符合词法 fallback 的能力边界。

## min_score 对照

| min_score | Recall@5 | Answered | No-answer Refusal | Permission Refusal | Wrong Unanswerable | Leak |
|---:|---:|---:|---:|---:|---:|---:|
| 0.15 | 0.79 | 0.91 | 0.25 | 0.40 | 0.67 | 0 |
| 0.20 | 0.50 | 0.71 | 0.50 | 0.60 | 0.44 | 0 |
| 0.25 | 0.31 | 0.48 | 1.00 | 1.00 | 0.00 | 0 |
| 0.35 | 0.14 | 0.14 | 1.00 | 1.00 | 0.00 | 0 |

0.15 提高召回但性能哈希碰撞会让无关问题误答。0.25 使无答案和权限题全部拒答，并把越权和误答降到 0，因此作为当前 fallback 的安全基线。

这同时说明：低召回不是通过放宽安全阈值来掩盖，而应该通过更换语义 Embedding、增加 BM25/RRF、重排和 query rewrite 改进。

## 当前结论

- 安全指标达到基线：越权泄露 0、不可回答误答 0。
- 每个已回答结果都带通过校验的引用与 span。
- 语义召回不足是下一阶段主要优化目标。
- FeatureHashEmbedder 仅适合作为可复现工程基线，不适合用于评价真实语义检索算法。

