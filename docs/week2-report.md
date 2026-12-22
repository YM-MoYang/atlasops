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

## 更换真实模型后的重新校准项

本轮不训练或微调模型，只更新配置、索引和实验流程：

1. **重新建立向量索引**：FeatureHash 为 256 维确定性词法向量，`bge-m3` 为 1024 维语义向量，两者空间不兼容，旧向量不能复用。
2. **重新校准分数阈值**：Embedding 的余弦分数与 Cross-Encoder logits 尺度不同，不能沿用 fallback 的绝对阈值。
3. **重新校准 RRF 权重**：Dense 候选进入融合前使用新阈值，需要重新确认 Dense/Sparse 权重。
4. **冻结配置后运行独立 Test**：阈值和权重只在 69 题 Dev 上选择，锁定后在 31 题 Test 上完成最终四模式消融。
5. **重测延迟**：模型加载、CUDA 首次调度、批大小和候选预算都会改变 p50/p95，因此延迟在同一轮 Test 中重新测量。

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

题目按题型和稳定 hash 确定性分层：

```text
Dev: 69 questions
Test: 31 questions
```

Test 分布：single-hop 11、multi-hop 6、table 4、version 2、no-answer 3、permission 5。阈值、RRF 权重和模型选择只使用 Dev；锁定后只在 Test 运行最终结果。

## Dev 集阈值校准

真实 Embedding 的 cosine 分数尺度与 FeatureHash 不同。Dev 集上扫描结果：

| Dense min | Recall@5 | nDCG@5 | 回答率 | 无答案拒答 | 权限拒答 | 不可回答误答 |
|---:|---:|---:|---:|---:|---:|---:|
| 0.45 | 0.972 | 0.946 | 0.981 | 0.167 | 0.200 | 0.812 |
| 0.50 | 0.915 | 0.895 | 0.943 | 0.667 | 0.600 | 0.375 |
| 0.55 | 0.849 | 0.838 | 0.887 | 1.000 | 0.900 | 0.062 |
| **0.60** | **0.632** | **0.636** | **0.679** | **1.000** | **1.000** | **0.000** |
| 0.65 | 0.443 | 0.454 | 0.491 | 1.000 | 1.000 | 0.000 |

BM25 Dev 校准：2.5 阈值达到 Recall 0.896、误答 0、泄露 0；3.0 降至 Recall 0.858，因此选择 2.5。

RRF Dev 权重扫描（Sparse weight=1）：

| Dense weight | Recall@5 | nDCG@5 | MRR | 误答 |
|---:|---:|---:|---:|---:|
| 0.00 | 0.896 | 0.886 | 0.903 | 0 |
| 0.25 | 0.934 | 0.933 | 0.953 | 0 |
| **0.50** | **0.934** | **0.933** | **0.953** | **0** |
| 1.00 | 0.925 | 0.926 | 0.953 | 0 |
| 1.50 | 0.925 | 0.933 | 0.962 | 0 |

最终配置：

```text
Dense min_score = 0.60
Sparse min_score = 2.5
RRF k = 60
Dense weight = 0.5
Sparse weight = 1.0
Real reranker min_score = 0.0
```

真实 reranker 只重排已经通过 Dense/Sparse 安全阈值的候选，因此阈值为 0 不绕过上游安全过滤。

## 独立 Test：最终四模式消融

锁定配置后，在未参与调参的 31 题 Test 上运行：

| 模式 | Recall@5 | nDCG@5 | MRR | Precision@5 | 回答率 | 引用 Gold Precision | 无答案拒答 | 权限拒答 | 误答 | Leak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| bge-m3 Dense | 0.587 | 0.602 | 0.652 | 0.938 | 0.652 | 1.000 | 1.000 | 1.000 | 0 | 0 |
| BM25 Sparse | 0.804 | 0.809 | 0.826 | 0.821 | 0.870 | 0.950 | 1.000 | 1.000 | 0 | 0 |
| bge-m3 + BM25 Hybrid | **0.848** | 0.837 | 0.848 | 0.800 | 0.870 | 0.950 | 1.000 | 1.000 | 0 | 0 |
| Hybrid + bge-reranker-base | **0.848** | **0.849** | **0.870** | 0.800 | 0.870 | **1.000** | 1.000 | 1.000 | 0 | 0 |

本地端到端延迟：

| 模式 | p50 | p95 |
|---|---:|---:|
| bge-m3 Dense | 86.49 ms | 163.55 ms |
| BM25 Sparse | 0.22 ms | 0.38 ms |
| Hybrid | 70.56 ms | 80.32 ms |
| Hybrid+Rerank | 109.13 ms | 137.66 ms |

延迟包含本地查询 Embedding、检索、可执行 QA 和引用校验，不代表服务器部署性能；Hybrid/Rerank 的 p95 受首次 CUDA 调度和批处理影响。

结论：Hybrid 相比任一单独检索器提高 Recall；真实 reranker 不改变 Recall，但将 nDCG 从 0.837 提升到 0.849、MRR 从 0.848 提升到 0.870、引用 Gold Precision 从 0.950 提升到 1.000。

## 分类型结果

Hybrid+Rerank：

| 类型 | 题数 | Recall@5 | nDCG@5 | 成功回答 | 未达目标 |
|---|---:|---:|---:|---:|---:|
| Single-hop | 11 | 0.818 | 0.818 | 9 | 2 |
| Multi-hop | 6 | 0.750 | 0.756 | 5 | 1 |
| Table | 4 | 1.000 | 1.000 | 4 | 0 |
| Version | 2 | 1.000 | 1.000 | 2 | 0 |
| No answer | 3 | — | — | 0 误答 | 0 |
| Permission | 5 | — | — | 0 误答 | 0 |

主要错误：

- q070：handbook + cache 需要两个文档，当前单一查询向量不稳定。
- q044：P3 的 “next business day” 词法信号弱，跨过 Dense 安全阈值。
- q047：restore owner 问法与 “database team” 语义相关但分数不足。
- q064：得到两个 gold 中的一个，top-5 缺少另一个证据文档。

错误分类：多跳缺少查询分解、top-5 预算对多 gold evidence 不足、安全阈值导致语义低分误拒、问法改写差异、reranker 无法补回上游漏召回。

## 第二周结论

- 项目已具备真实本地 Embedding、Hybrid RRF 与 CrossEncoder 推理能力。
- 安全基线保持：越权泄露 0、不可回答误答 0。
- 真实模型带来可解释质量提升。
- 下一阶段应聚焦多跳查询分解、证据分组、候选预算和最小 UI。

## 当前限制

- 100 题是小型合成评测集，其中 69 题 Dev、31 题 Test。
- 真实 Qdrant server 与 PostgreSQL 尚未做部署级测试。
- BM25 仍在内存中。
- 本轮 QA 使用可执行证据 fallback，以隔离检索和重排消融；真实生成 LLM 尚未接入。
- 当前选择 bge-reranker-base 作为 8GB 显存稳健基线。

