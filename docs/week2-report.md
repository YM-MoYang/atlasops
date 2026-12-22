# 第二周验收报告：真实模型与 100 题消融

## 本地模型环境

硬件：

```text
GPU: NVIDIA GeForce RTX 4060 Laptop GPU, 8GB VRAM
RAM: 16GB
```

实际安装版本：

```text
torch 2.14.1+cu130
CUDA 13.0
transformers 5.27.1
sentence-transformers 6.3.0
```

本地模型：

```text
Embedding: BAAI/bge-m3, 1024 dimensions
Reranker: BAAI/bge-reranker-base
```

缓存位于 `D:\AtlasOps\local\hf-cache`，约 5.30GB，被 Git 忽略，不会上传 GitHub。最终评测在 `HF_HUB_OFFLINE=1` 和 `TRANSFORMERS_OFFLINE=1` 下完成。

## 依赖隔离

PyTorch 与 Sentence Transformers 位于可选组 `project.optional-dependencies.ml`。Windows 的 torch 通过显式 `pytorch-cu130` 索引解析；普通开发与测试仍可使用轻量 fallback。

## 评测集扩展

`data/seed/questions.jsonl` 从 30 道扩展到 100 道：

| 类型 | 题数 |
|---|---:|
| Single-hop | 35 |
| Multi-hop | 19 |
| Table | 14 |
| Version | 8 |
| No answer | 9 |
| Permission | 15 |
| Total | 100 |

其中 76 道可回答、24 道不可回答或无权回答。每题继续经过租户、ACL、current revision、gold evidence 和多跳证据数量校验。

## 阈值校准

真实 Embedding 的 cosine 分数尺度与 FeatureHash 不同。bge-m3 Dense 分数扫描：

| Dense min | Recall@5 | 回答率 | 无答案拒答 | 权限拒答 | 不可回答误答 |
|---:|---:|---:|---:|---:|---:|
| 0.35 | 0.987 | 1.000 | 0.000 | 0.067 | 0.958 |
| 0.45 | 0.967 | 0.987 | 0.222 | 0.267 | 0.750 |
| 0.55 | 0.809 | 0.855 | 1.000 | 0.867 | 0.083 |
| **0.60** | **0.618** | **0.671** | **1.000** | **1.000** | **0.000** |
| 0.65 | 0.434 | 0.474 | 1.000 | 1.000 | 0.000 |

最终配置：

```text
Dense min_score = 0.60
Sparse min_score = 3.0
Real reranker min_score = 0.0
```

真实 reranker 只重排已经通过 Dense/Sparse 安全阈值的候选，因此阈值为 0 不绕过上游安全过滤。

## 四模式消融

同一 100 题、`top_k=5`：

| 模式 | Recall@5 | nDCG@5 | MRR | Precision@5 | 回答率 | 引用 Gold Precision | 无答案拒答 | 权限拒答 | 误答 | Leak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| bge-m3 Dense | 0.618 | 0.626 | 0.665 | 0.930 | 0.671 | 0.980 | 1.000 | 1.000 | 0 | 0 |
| BM25 Sparse | 0.829 | 0.830 | 0.849 | 0.835 | 0.882 | 0.955 | 1.000 | 1.000 | 0 | 0 |
| bge-m3 + BM25 Hybrid | 0.895 | 0.891 | 0.908 | 0.820 | 0.921 | 0.971 | 1.000 | 1.000 | 0 | 0 |
| Hybrid + bge-reranker-base | **0.895** | **0.900** | **0.921** | 0.820 | 0.921 | **1.000** | 1.000 | 1.000 | 0 | 0 |

本地端到端延迟：

| 模式 | p50 | p95 |
|---|---:|---:|
| bge-m3 Dense | 82.61 ms | 102.25 ms |
| BM25 Sparse | 0.25 ms | 0.46 ms |
| Hybrid | 92.16 ms | 245.09 ms |
| Hybrid+Rerank | 121.78 ms | 149.76 ms |

延迟包含本地查询 Embedding、检索、可执行 QA 和引用校验，不代表服务器部署性能；Hybrid/Rerank 的 p95 受首次 CUDA 调度和批处理影响。

结论：bge-m3 + BM25 将 Recall/nDCG 提升到约 0.90；真实 bge-reranker-base 不改变 Recall，但将 nDCG 从 0.891 提升到 0.900、MRR 从 0.908 提升到 0.921、引用 Gold Precision 从 0.971 提升到 1.000。

## 分类型结果

Hybrid+Rerank：

| 类型 | 题数 | Recall@5 | nDCG@5 | 成功回答 | 未达目标 |
|---|---:|---:|---:|---:|---:|
| Single-hop | 35 | 0.914 | 0.914 | 32 | 3 |
| Multi-hop | 19 | 0.737 | 0.756 | 16 | 3 |
| Table | 14 | 1.000 | 1.000 | 14 | 0 |
| Version | 8 | 1.000 | 1.000 | 8 | 0 |
| No answer | 9 | — | — | 0 误答 | 0 |
| Permission | 15 | — | — | 0 误答 | 0 |

主要错误：

- q015、q066：Globex token + release 多跳题召回不足。
- q070：handbook + cache 需要两个文档，当前单一查询向量不稳定。
- q044：P3 的 “next business day” 词法信号弱，跨过 Dense 安全阈值。
- q047：restore owner 问法与 “database team” 语义相关但分数不足。
- q054：25/50/100 百分比表述未稳定命中。
- q011、q013、q063、q064 得到部分证据，但 top-5 缺少第二个 gold 文档。

错误分类：多跳缺少查询分解、top-5 预算对多 gold evidence 不足、安全阈值导致语义低分误拒、问法改写差异、reranker 无法补回上游漏召回。

## 第二周结论

- 项目已具备真实本地 Embedding、Hybrid RRF 与 CrossEncoder 推理能力。
- 安全基线保持：越权泄露 0、不可回答误答 0。
- 真实模型带来可解释质量提升。
- 下一阶段应聚焦多跳查询分解、证据分组、候选预算和最小 UI。

## 当前限制

- 100 题是小型合成评测集。
- 真实 Qdrant server 与 PostgreSQL 尚未做部署级测试。
- BM25 仍在内存中。
- 本轮 QA 使用可执行证据 fallback，以隔离检索和重排消融；真实生成 LLM 尚未接入。
- 当前选择 bge-reranker-base 作为 8GB 显存稳健基线。

