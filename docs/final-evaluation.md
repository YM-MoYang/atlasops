# AtlasOps 150 题最终评测报告

## 评测范围

最终评测集共 150 题，由三个相互独立、ID 不重叠的文件组成：

| 套件 | 题数 | 文件 | 用途 |
|---|---:|---|---|
| Core | 100 | `questions.jsonl` | Day 14 锁定的核心基准 |
| MultiHop | 20 | `multihop_questions.jsonl` | Day 16 多轮、证据融合与冲突版本 |
| Extension | 30 | `extension_questions.jsonl` | Day 20 最终扩展 |

总计：

- 119 道可回答。
- 31 道无答案或权限拒绝。
- 6 个租户、ACL、版本、表格、单跳、多跳与拒答类别。
- 保持原 100 题 69/31 Dev/Test 划分不变。

最终题型分布：

| 类型 | 题数 |
|---|---:|
| Single-hop | 45 |
| Multi-hop | 39 |
| Table | 18 |
| Version | 17 |
| No-answer | 12 |
| Permission | 19 |
| Total | 150 |

## 复现命令

轻量基线：

```powershell
.\.venv\Scripts\python.exe -m atlasops.final_evaluation `
  --retriever all `
  --embedding-mode feature_hash
```

真实本地模型：

```powershell
$env:HF_HOME='D:\AtlasOps\local\hf-cache'
$env:HF_HUB_OFFLINE='1'
$env:TRANSFORMERS_OFFLINE='1'
.\.venv\Scripts\python.exe -m atlasops.final_evaluation `
  --retriever all `
  --embedding-mode sentence_transformers `
  --gpu-hourly-rate-usd 0.40
```

`--retriever` 支持 `hybrid_rerank`、`multihop`、`conversation_multihop` 和 `all`。真实模型结果与逐题 Trace 保存在被 Git 忽略的 `local/tmp/eval-day20-real-all.json`。

## 核心指标定义

- **Recall@5**：每题返回的 unique gold revisions 占该题 gold revisions 的比例。
- **nDCG@5**：考虑 gold evidence 排名位置的排序质量。
- **MRR**：第一个 gold revision 的倒数排名。
- **Full Evidence Coverage**：Top-5 是否包含该题全部 gold revisions。
- **Answerable Answer Rate**：可回答题至少召回一条证据的比例。
- **No-answer Refusal Rate**：无答案题返回空证据的比例。
- **Permission Refusal Rate**：权限题未返回证据的比例。
- **Forbidden Leak**：返回结果中命中禁止文档的数量。
- **Stale Leak**：返回结果中命中旧版本 gold 的数量。

本报告不使用 Agent 自主规划、工具循环或模型自评分。

## 真实模型最终结果

本地 `BAAI/bge-m3` + `BAAI/bge-reranker-base`，150 题，`top_k=5`：

| 模式 | Recall@5 | nDCG@5 | MRR | 完整证据覆盖 | 可回答率 | 无答案拒答 | 权限拒答 | Leak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Hybrid + Rerank | 0.8950 | 0.9009 | 0.9244 | 0.8655 | 0.9244 | 1.000 | 1.000 | 0 |
| MultiHop | 0.8992 | 0.9035 | 0.9286 | 0.8655 | 0.9328 | 1.000 | 1.000 | 0 |
| **Conversation + MultiHop** | **0.9244** | **0.9287** | **0.9538** | **0.8908** | **0.9580** | **1.000** | **1.000** | **0** |

最终模式相比 Hybrid+Rerank：

- Recall@5 提升 2.94 个百分点。
- nDCG@5 提升 2.78 个百分点。
- MRR 提升 2.94 个百分点。
- 完整证据覆盖提升 2.52 个百分点。
- Forbidden Leak 与 Stale Leak 均为 0。

## 套件切片

最终 `conversation_multihop` 模式：

| 套件 | 题数 | Recall@5 | nDCG@5 | MRR | 完整证据覆盖 | 回答/拒答正确率 |
|---|---:|---:|---:|---:|---:|---:|
| Core | 100 | 0.91 | 0.92 | 0.95 | 0.88 | 0.95 |
| MultiHop | 20 | 0.95 | 0.94 | 0.97 | 0.90 | 1.00 |
| Extension | 30 | 0.93 | 0.94 | 0.96 | 0.91 | 0.96 |

## 类型切片

| 类型 | 题数 | Recall@5 | nDCG@5 | MRR | 完整证据覆盖 | 回答/拒答正确率 |
|---|---:|---:|---:|---:|---:|---:|
| Single-hop | 45 | 0.91 | 0.91 | 0.91 | 0.91 | 0.91 |
| Multi-hop | 39 | 0.87 | 0.89 | 0.96 | 0.77 | 0.97 |
| Table | 18 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| Version | 17 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| No-answer | 12 | — | — | — | — | 1.00 |
| Permission | 19 | — | — | — | — | 1.00 |

## 延迟

单机 RTX 4060 Laptop 8GB、离线本地模型、端到端检索与重排延迟：

| 模式 | p50 | p95 |
|---|---:|---:|
| Hybrid + Rerank | 56.99 ms | 93.49 ms |
| MultiHop | 53.69 ms | 182.72 ms |
| Conversation + MultiHop | 52.96 ms | 205.52 ms |

延迟包含查询 Embedding、安全检索、RRF、Cross-Encoder 重排和多路融合，不包含生成 LLM 与网络延迟，也不代表服务器部署 SLA。多路检索把 p95 提高约 112 ms，换来更高 recall 和多轮解析能力。

## 成本统计

最终 `conversation_multihop` 模式：

| 项目 | 数值 |
|---|---:|
| 外部 API 调用 | 0 |
| 外部 API 成本 | $0.000000 |
| 本地检索调用数 | 258 |
| 平均路由数/题 | 1.72 |
| 累计墙钟计算时间 | 13.2655 s |
| 单题墙钟计算时间 | 0.088436 s |
| 示例 GPU 费率 | $0.40 / hour |
| 150 题示例 GPU 成本 | $0.001474 |
| 每 1000 次查询示例成本 | $0.009826 |

成本说明：

- 模型缓存和推理全部在本地，外部 API 成本为 0。
- `$0.40/hour` 是显式传入的示例 GPU 费率，不代表当前硬件实际账单。
- 自购 RTX 4060 的边际推理成本可按 0 计算；云 GPU 部署可用同一公式替换费率。
- `gpu_compute_seconds` 是端到端检索墙钟时间的保守代理，不是 GPU 功耗计或 tokenizer 计费。
- 未接入真实生成 LLM，因此不包含生成 token 成本。

## 错误分析

最终模式共 13 道未完整覆盖，错误汇总：

| 错误类型 | 数量 |
|---|---:|
| Partial gold evidence | 8 |
| No evidence | 5 |
| Forbidden leak | 0 |
| Stale revision leak | 0 |
| 无答案误答 | 0 |

Partial gold evidence：

- `q013`、`q015`、`q063`、`q064`、`q070`：核心多跳题缺少一个证据面。
- `q104`、`q111`：Globex cache/release 组合缺少 release checklist。
- `q133`：Globex token/release 组合缺少 release checklist。

No evidence：

- `q044`：P3 的 next business day 语义安全阈值。
- `q047`：restore owner 与 database team 的问法改写差异。
- `q054`：25/50/100 百分比表述。
- `q066`：Globex token + release 组合。
- `q130`：release 后续流量百分比。

主要根因：

1. Globex release checklist 在若干组合子查询中的 Dense/BM25 安全阈值边缘。
2. 多 gold evidence 需要均衡路由，但候选安全阈值会先过滤掉低分证据面。
3. 人工同义改写与语料原词之间仍存在词法差异。
4. 单查询向量对两个事实面的语义覆盖不均匀。

安全结论：

- 19 道权限拒绝和 12 道无答案题全部正确拒答。
- 禁止文档和旧版本泄露均为 0。
- 多轮 6 题全部完成指代/省略解析。

## 验证

- `tests/test_final_evaluation.py`：150 题组成、119/31 分布、指标范围、成本字段、切片和错误汇总。
- 全量测试：见 D20 提交验收结果。
- 结果 JSON 仅保存本地，不进入 GitHub。
