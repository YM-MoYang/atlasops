# AtlasOps v1.2.0

AtlasOps v1.2.0 完成了公开外部 Benchmark 外部泛化评测体系建设、中文多轮指代消解升级与流式引用解析加固，用 4 个真实公开数据集与 95% Bootstrap 置信区间验证了 AtlasOps 检索、重排、多跳、多轮改写与真实 DeepSeek 引用生成的泛化能力。

## Highlights

- **公开 Benchmark 评测框架**：新增 [public_benchmark_loaders.py](../src/atlasops/public_benchmark_loaders.py) 与 [public_benchmarks.py](../src/atlasops/public_benchmarks.py)，支持 BEIR（`SciFact`、`NFCorpus`）、HotpotQA（`distractor/validation`）、CANARD（`test`）及外部 Wikipedia ALCE 风格引用生成评测，全部内置 1,000 次 Bootstrap 95% 置信区间，并配离线单元测试。
- **中文多轮指代与省略消解**：升级 [conversation.py](../src/atlasops/conversation.py)，在保留全部英文规则的同时支持中文代词（`它/它们/这个/那个/其/该策略`）与省略追问（`那...呢/另外...`）的确定性无 LLM 消解。
- **流式 `<citations>` JSON 容错加固**：升级 [generation.py](../src/atlasops/generation.py) 解析器，修复 Markdown/未转义引号引起的流式引用块 JSON 失败，同时严格保留 `CitationValidator` 逐字原文 span 校验。

## Verified External Benchmark Results (Zero-Shot / Frozen Test)

硬件与模型：RTX 4060 8GB（CUDA `fp16`）+ 本地 `BAAI/bge-m3` + `BAAI/bge-reranker-base` + DeepSeek 官方 `deepseek-chat` 原生流式。

```text
Tests:                           132 passed (ruff & JS syntax clean)
BEIR / SciFact (5,183 docs, 300 queries):
  BM25 -> Dense -> Hybrid -> Hybrid+Rerank nDCG@10:
  0.6438 -> 0.6415 -> 0.6838 -> 0.7220 (+8.05pp vs Dense)
  Hybrid+Rerank Recall@10:       0.8428 [0.8036, 0.8852]
BEIR / NFCorpus (3,633 docs, 323 queries):
  Hybrid RRF nDCG@10:            0.3405 [0.3052, 0.3743]
  Hybrid+Rerank MRR@10:          0.5682 (+5.59pp vs BM25)
HotpotQA distractor (300 multi-hop questions):
  Hybrid+Rerank Full Coverage:   0.9100 (Comparison 1.000, Bridge 0.8911)
  MultiHop Full Coverage:        0.9000 (Comparison 1.000, Bridge 0.8790)
CANARD test (300 conversational turns):
  Original -> AtlasOps Resolved Recall@5: 0.7267 -> 0.9000 (+17.33pp, non-overlapping 95% CI)
  Original -> AtlasOps Resolved MRR@5:    0.5609 -> 0.8013 (+24.04pp, non-overlapping 95% CI)
External Wikipedia Citations (30 HotpotQA questions, real deepseek-chat):
  Citation Validation Pass Rate: 1.0000 (30/30, 0 errors)
  Citation Precision / Recall:   0.9722 / 0.9333
  Gold Answer Contains Rate:     0.9667 (29/30)
  TTFT p50 / E2E p50:            430.13 ms / 1017.76 ms
  Real Usage / Cost:             27,353 tokens ($0.010603)
```

## Documentation

- [Public Benchmarks Report](public-benchmarks.md)
- [Real LLM Evaluation](llm-evaluation.md)
- [Red-Team Security Report](redteam-report.md)
- [Changelog](../CHANGELOG.md)
