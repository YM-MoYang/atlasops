# AtlasOps v1.0.0

AtlasOps v1.0.0 是一个可复现、可评测的多租户企业 RAG 知识库。

## Highlights

- 多租户、ACL 前置过滤与 current-revision 数据库二次复核。
- Markdown / TXT / 文本型 PDF 上传、异步摄取、失败重试与父子块。
- bge-m3 Dense、BM25 Sparse、Weighted RRF 与 bge-reranker-base。
- 确定性多轮指代解析、多跳查询拆解、证据融合与旧版本拒绝。
- Evidence-only 问答、严格引用 quote/span 校验与无证据拒答。
- SSE 问答流和 retrieval / evidence / generation / validation 阶段 Trace。
- Local-first Web UI：聊天、证据侧栏、引用跳转、上传和任务状态。
- 文档增量更新、管理员删除、历史版本回切与对象/索引一致性。
- Prompt injection 证据转义与安全回归测试。
- 150 题最终评测、p50/p95、成本代理与自动错误分析。

## Verified baseline

```text
Tests:                         110 passed
Final mode:                    Conversation + MultiHop
Questions:                     150 (119 answerable / 31 refusal)
Recall@5:                      0.9244
nDCG@5:                        0.9287
MRR:                           0.9538
Full evidence coverage:        0.8908
No-answer refusal:             1.000
Permission refusal:            1.000
Forbidden leak:                0
Stale-revision leak:           0
p50 / p95:                     52.96 ms / 205.52 ms
External API cost:             $0
```

真实模型：`BAAI/bge-m3` + `BAAI/bge-reranker-base`，RTX 4060 Laptop 8GB，离线本地缓存。

## Quick start

```powershell
git clone https://github.com/YM-MoYang/atlasops.git
cd atlasops
uv sync
uv run pytest
uv run python -m atlasops.final_evaluation --embedding-mode feature_hash
uv run uvicorn atlasops.main:app --reload
```

## Documentation

- [README](../README.md)
- [Architecture](architecture.md)
- [Final evaluation](final-evaluation.md)
- [Data card](data-card.md)
- [Security and consistency](security-consistency.md)
- [Streaming and trace](streaming-trace.md)
- [Clean clone](clean-clone.md)

## Scope

本项目聚焦企业 RAG 的权限、版本、证据、引用、可观测性与评测，不包含自主 Agent、工具循环、外部系统写操作、OCR 或 Kubernetes 部署。
