# AtlasOps v1.1.0 真实 LLM 端到端生成评测报告

## 评测目的与范围

本报告记录 AtlasOps 首次接入**真实生成大模型（DeepSeek 官方 `deepseek-chat` 原生 `stream: true` 流式接口）**后的端到端评测结果，用于填补 `v1.0.0` 仅验证检索层与 `extractive` 回退的空白。

- **检索链路**：本地离线 `BAAI/bge-m3`（CUDA）+ 内存 BM25 + Weighted RRF + 本地离线 `BAAI/bge-reranker-base`（CUDA）+ `Conversation + MultiHop`（`top_k=5`）。
- **生成链路**：`OpenAICompatibleGenerationProvider.stream_generate`（DeepSeek 官方 `https://api.deepseek.com/v1`，模型 `deepseek-chat`，`temperature=0`，原生流式双段协议 + `CitationValidator` fail-closed 校验）。
- **评测集**：由 [llm_evaluation.py](../src/atlasops/llm_evaluation.py) 从 150 题基准中按 6 类题型与 3 个套件（`core` / `multihop` / `extension`）**确定性分层抽样 36 题**（每类 6 题，共 24 道可回答、12 道无答案或权限拒绝；无人工挑题、未用评测集反向调参）。
- **复现命令**：

```powershell
.\.venv\Scripts\python.exe -m atlasops.llm_evaluation `
  --sample-size 36 `
  --embedding-mode sentence_transformers `
  --generation-mode openai_compatible `
  --output local/tmp/eval-v11-deepseek.json
```

原始逐题输出保存在被 Git 忽略的 `local/tmp/eval-v11-deepseek.json`。

---

## 核心端到端指标

| 指标 | 实测结果 | 说明 |
|---|---:|---|
| 评测题数 | 36 | 24 可回答 / 12 无答案或权限题 |
| Retrieval Recall@5 | **0.9583** | 23 / 24 可回答题完成召回（1 题流式契约报错计 0） |
| 严格引用校验通过率 | **1.0000** | 23 / 23 正常返回的回答全部通过精确原文 quote/span 校验 |
| Citation Precision | **0.9565** | 模型引用 `revision_id` 命中 `gold_evidence` 的精准率 |
| Citation Recall | **0.9375** | 模型引用覆盖标准 `gold_evidence` 的召回率 |
| Grounded Answer Rate | **0.9583** | 23 / 24 可回答题输出经校验的带引用回答 |
| Key-Fact 词法命中率 | **0.6756** | 仅作确定性词法下界参考（见下方误差分析） |
| 无答案拒答率 | **1.0000** | 6 / 6 正确拒答（未触发 LLM 调用） |
| 权限拒答率 | **1.0000** | 6 / 6 正确拒答（未触发 LLM 调用） |
| Forbidden Leak / Stale Leak | **0 / 0** | 零越权泄露、零旧版本泄露 |

---

## 分题型表现

| 类别 | 题数 | 成功带引用作答 | Citation Precision | Citation Recall | Key-Fact 词法命中 |
|---|---:|---:|---:|---:|---:|
| `single_hop` | 6 | 6 | 0.917 | 1.000 | 0.713 |
| `multi_hop` | 6 | 6 | 1.000 | 0.917 | 0.696 |
| `table` | 6 | 5 | 1.000 | 0.833 | 0.647 |
| `version` | 6 | 6 | 0.917 | 1.000 | 0.641 |
| `no_answer` | 6 | 0（全拒答） | — | — | — |
| `permission` | 6 | 0（全拒答） | — | — | — |

---

## 真实流式延迟与 Token 账单成本

| 项目 | 实测数值 |
|---|---:|
| 实际外部 LLM API 调用次数 | 23 次（12 道拒答题在检索阶段即拦截，0 LLM 消耗） |
| 原生流式 TTFT p50 / p95 | **`315.54 ms`** / **`533.61 ms`** |
| 端到端延迟 E2E p50 / p95 | **`701.72 ms`** / **`1064.02 ms`** |
| 真实输入 Token（`prompt_tokens`） | `6,676` |
| 真实输出 Token（`completion_tokens`） | `2,190` |
| 真实总 Token（`total_tokens`） | **`8,866`** |
| 按公开单价估算成本（`$0.27/1M` 输入、`$1.10/1M` 输出） | **`$0.004212`**（36 题合计） |
| 折算每 1,000 次查询估算 API 成本 | **`$0.1170`** |

---

## 逐案误差与根因分析（真实暴露的问题）

真实接入 LLM 后，暴露出 3 类在 `extractive` 阶段看不到的真实工程现象：

1. **流式引用块 JSON 契约偶发失败（1 / 24 = 4.2%，`q137`）**
   - `q137`（Globex 费用表查询）在 `stream_generate` 模式下，模型输出尾部 `<citations>` JSON 数组时未正确转义导致解析失败（`streamed citations block violated the JSON contract`）。
   - 系统按 fail-closed 原则拒绝了该次响应，未展示无依据回答。后续可在流式尾段解析失败时增加 1 次轻量 JSON 修复调用或放宽表格引号容错。
2. **单文档 `max_per_logical_document=1` 导致同文档多章节上下文不足（`q016`、`q141`）**
   - `acme-token-policy-r2` 包含多个章节（轮换周期表、24 小时重叠窗口、版本历史）。因为多跳配置将每篇逻辑文档限制为最多 1 个子块，部分题目只把“版本历史/应急吊销”章节送进上下文，未覆盖另一章节的具体数值。
   - **积极信号**：面对上下文未涵盖的细节，DeepSeek 严格遵守 evidence-only 约束，明确回答“当前证据未说明该数值”而未编造幻觉，验证了高忠实度（Faithfulness）。后续在 Sprint 2 可按同文档多子块合并策略优化。
3. **词法 Key-Fact 指标低估自然语言同义表达（`q003`、`q014`）**
   - 例如 `q003` 标准答案为 `"Thirty-five days."`，DeepSeek 正确回答 `"Acme production backups are retained for 35 days [S1]."`；`q014` 标准答案写 `"0.6 percent"`，DeepSeek 写 `"0.6%"`。两者事实完全正确但词法重合度分别仅计 `0.33` 和 `0.50`。因此 `key_fact_match_rate`（`0.6756`）仅作严格词法下界，不代表最终人工语义正确率。

---

## 评测边界声明

- 本评测仍运行在 AtlasOps 自建双租户合成语料（36 题分层样本）上，用于验证**真实 LLM 生成、原生流式、引用校验与真实 Token 成本**，尚不能替代公开 benchmark 外部泛化证明（将在 Sprint 2 接入 BEIR / HotpotQA / CANARD / ALCE）。
- 延迟为本机单线程顺序调用实测值（含跨网访问 DeepSeek API），不代表高并发生产 SLA。
