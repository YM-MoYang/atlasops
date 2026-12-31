# AtlasOps v1.2.0 公开 Benchmark 外部泛化评测报告

## 评测原则与防污染声明

本报告用于在**完全外部的公开数据集**上检验 AtlasOps 的检索、重排、多跳、多轮改写与真实 LLM 引用生成能力，直接回应“自建 150 题语料是否过拟合”的质疑。

- **严格零样本 / 冻结 Test**：所有公开数据集均从官方源下载至被 Git 忽略的 `local/benchmarks/` 目录，**未对公开 Test/Validation 集做任何 Prompt、阈值或权重反向调参**。
- **统计显著性**：核心指标均附带 **1,000 次 Bootstrap 95% 置信区间**（`[ci95_low, ci95_high]`），固定随机种子 `seed=42`。
- **硬件与模型**：RTX 4060 Laptop 8GB（CUDA `fp16`、`max_seq_length=512`），离线本地 `BAAI/bge-m3` + `BAAI/bge-reranker-base`；外部生成引用评测使用 DeepSeek 官方 `deepseek-chat` 原生流式接口。
- **复现命令**：

```powershell
.\.venv\Scripts\python.exe -m atlasops.public_benchmarks `
  --task all `
  --embedding-mode sentence_transformers `
  --generation-mode openai_compatible `
  --hotpot-limit 300 `
  --canard-limit 300 `
  --llm-limit 30 `
  --output local/tmp/public-benchmarks-v12.json
```

完整原始 JSON 保存在被 Git 忽略的 `local/tmp/public-benchmarks-v12.json`。

---

## 一、零样本信息检索：BEIR（`SciFact` & `NFCorpus`）

使用官方 UKP TU-Darmstadt BEIR 完整测试集（无下采样），对比 AtlasOps 内部 4 档检索链路：

### 1. BEIR / `SciFact`（5,183 篇科学文献摘要，300 道完整测试题，`top_k=10`）

| 检索模式 | Recall@10 (95% CI) | nDCG@10 (95% CI) | MRR@10 (95% CI) |
|---|---:|---:|---:|
| BM25 Sparse | `0.7670` (`[0.7187, 0.8170]`) | `0.6438` (`[0.5980, 0.6916]`) | `0.6096` (`[0.5584, 0.6589]`) |
| Dense (`bge-m3`) | `0.7751` (`[0.7279, 0.8223]`) | `0.6415` (`[0.5965, 0.6883]`) | `0.6080` (`[0.5617, 0.6579]`) |
| Hybrid Weighted RRF | `0.8333` (`[0.7922, 0.8767]`) | `0.6838` (`[0.6421, 0.7287]`) | `0.6471` (`[0.6009, 0.6952]`) |
| **Hybrid + Cross-Encoder Rerank** | **`0.8428`** (`[0.8036, 0.8852]`) | **`0.7220`** (`[0.6786, 0.7636]`) | **`0.6903`** (`[0.6442, 0.7361]`) |

- **结论**：`Hybrid RRF` 相比单路 Dense 把 Recall@10 提升 **+5.82 个百分点**；叠加 `bge-reranker-base` 后，**nDCG@10 达到 `0.7220`（较 Dense +8.05pp）**，**MRR@10 达到 `0.6903`（较 Dense +8.23pp）**，检索收益在外部科学文献语料上高度稳健。

### 2. BEIR / `NFCorpus`（3,633 篇医学营养文献，323 道完整测试题，`top_k=10`）

| 检索模式 | Recall@10 (95% CI) | nDCG@10 (95% CI) | MRR@10 (95% CI) |
|---|---:|---:|---:|
| BM25 Sparse | `0.1419` (`[0.1172, 0.1674]`) | `0.2991` (`[0.2656, 0.3313]`) | `0.5123` (`[0.4632, 0.5613]`) |
| Dense (`bge-m3`) | `0.1504` (`[0.1257, 0.1760]`) | `0.3180` (`[0.2821, 0.3499]`) | `0.5230` (`[0.4735, 0.5710]`) |
| Hybrid Weighted RRF | **`0.1647`** (`[0.1389, 0.1919]`) | **`0.3405`** (`[0.3052, 0.3743]`) | `0.5519` (`[0.5055, 0.6002]`) |
| Hybrid + Cross-Encoder Rerank | `0.1621` (`[0.1372, 0.1880]`) | `0.3380` (`[0.3042, 0.3706]`) | **`0.5682`** (`[0.5171, 0.6165]`) |

- **如实观察**：`NFCorpus` 每题关联相关文档较多（常超 10 篇，故 Recall@10 天然在 `0.14–0.17` 区间）。Hybrid RRF 在 nDCG@10（`0.3405`）和 Recall@10（`0.1647`）上均显著优于单路 BM25 与 Dense；Cross-Encoder 重排进一步把头部排序 **MRR@10 拉高至 `0.5682`**（较 BM25 +5.59pp），但在深排名覆盖上与 RRF 基本持平。

---

## 二、多跳多文档证据覆盖：HotpotQA（`distractor/validation`，300 题）

在 300 道冻结的 HotpotQA 多跳题（52 道 `comparison` 比较题 + 248 道 `bridge` 桥接题，每题 10 篇 Wikipedia 候选段落含 2 篇 gold supporting facts + 8 篇强干扰项）上评测 `top_k=5`：

| 模式 | Recall@5 (95% CI) | nDCG@5 (95% CI) | 整体双证据覆盖 | Comparison 覆盖 | Bridge 覆盖 |
|---|---:|---:|---:|---:|---:|
| Hybrid + Rerank | `0.9517` (`[0.9333, 0.9683]`) | `0.9296` (`[0.9110, 0.9473]`) | `0.9100` (`[0.8767, 0.9400]`) | **`1.0000`** | `0.8911` |
| MultiHop（规则拆解，99 题触发） | `0.9467` (`[0.9283, 0.9650]`) | `0.9169` (`[0.8965, 0.9345]`) | `0.9000` (`[0.8633, 0.9333]`) | **`1.0000`** | `0.8790` |

- **如实工程结论**：
  1. 在 `comparison` 比较题上，AtlasOps 两套链路均实现 **`100.0%`** 的完整双文档证据覆盖；
  2. 在 `bridge` 桥接题（第二跳实体必须先读完第一跳文档才能得知）上，单轮静态规则拆解 `RuleBasedQueryPlanner` 无法凭空发现隐藏的中间实体，反而可能稀释原查询权重（`0.8911 → 0.8790`）。这清晰标定了规则多跳的适用边界：适合显式双实体/多方面比较，而深层桥接多跳需要迭代检索（hop-1 抽取实体后再检索 hop-2）。

---

## 三、多轮指代改写与检索增益：CANARD（`test`，300 轮）

在 300 轮冻结的 CANARD 测试对话（覆盖 37 个独立 Wikipedia 主题页面）上，对比“原始指代问句 → AtlasOps 零 LLM 规则消解（`ConversationQueryResolver`）→ 人工标准改写上限（Upper Bound）”：

| 查询版本 | 对人工改写的 Token F1 (95% CI) | 池内 Dense Recall@5 (95% CI) | 池内 Dense MRR@5 (95% CI) |
|---|---:|---:|---:|
| 原始问句（未消解） | `0.7071` (`[0.6860, 0.7289]`) | `0.7267` (`[0.6733, 0.7767]`) | `0.5609` (`[0.5128, 0.6088]`) |
| **AtlasOps 规则消解**（触发率 `37.33%`） | **`0.7458`** (`[0.7260, 0.7658]`) | **`0.9000`** (`[0.8667, 0.9300]`) | **`0.8013`** (`[0.7619, 0.8389]`) |
| 人工标准改写（理论上限） | `1.0000` | `0.9867` (`[0.9733, 0.9967]`) | `0.9721` (`[0.9528, 0.9878]`) |

- **显著性结论**：零 LLM 成本、亚毫秒级的 `ConversationQueryResolver` 将 CANARD 检索 **Recall@5 提升 +17.33 个百分点**（`0.7267 → 0.9000`），**MRR@5 提升 +24.04 个百分点**（`0.5609 → 0.8013`），**95% 置信区间完全不重叠**，以 `$0` 改写成本弥合了近三分之二（67%）与人工改写之间的检索鸿沟。

---

## 四、外部 Wikipedia 多跳引用生成：ALCE 风格（30 题，真实 DeepSeek）

在 30 道外部 HotpotQA 多跳题（15 `comparison` + 15 `bridge`，完全外部的 Wikipedia 段落）上，跑完整 `MultiHop + GroundedQAService + DeepSeek (deepseek-chat 原生流式) + CitationValidator`：

| 指标 | 实测结果 (95% CI) |
|---|---:|
| 严格引用校验通过率 | **`1.0000`**（30 / 30，0 解析或校验失败） |
| ALCE 风格 Citation Precision | **`0.9722`** (`[0.9278, 1.0000]`) |
| ALCE 风格 Citation Recall | **`0.9333`** (`[0.8667, 0.9833]`) |
| HotpotQA 标准答案命中率（normalized contains） | **`0.9667`**（29 / 30，CI `[0.8667, 1.0000]`） |
| 原生流式 TTFT p50 / E2E p50 | **`430.13 ms`** / **`1017.76 ms`** |
| 真实 Token 消耗 / 估算成本 | `27,353 tokens`（`23,476` 输入 + `3,877` 输出），**`$0.010603`** |

- **较 v1.1.0 改进验证**：Sprint 2 加固的流式 `<citations>` JSON 恢复解析器将流式引用块契约错误率从 v1.1.0 的 `4.2%`（1/24）降为 **`0%`（0/30）**，同时仍严格通过 `CitationValidator` 精确原文 span 校验。

---

## 五、边界与合规声明

- **数据许可**：`BEIR/SciFact`、`BEIR/NFCorpus`、`HotpotQA` 与 `CANARD` 仅下载到本地被 Git 忽略的 `local/benchmarks/` 用于零样本评测，不随本仓库分发原始语料。
- **ACL 与版本安全仍由自建基准覆盖**：上述公开数据集不含多租户 ACL 与文档版本冲突元数据，企业安全回归仍由 [final-evaluation.md](final-evaluation.md)（150 题）与 [redteam-report.md](redteam-report.md)（12 项红队）独立保障。
- **规模边界**：本次评测语料上限为 5,183 篇（`SciFact`），10 万级以上向量规模与并发压测将在 Sprint 3 接入 PostgreSQL + Qdrant Server 后推进。
