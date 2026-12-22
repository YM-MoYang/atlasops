# AtlasOps

AtlasOps 是一个面向研发运维团队的多租户企业 RAG 知识库。项目以可复刻、可评测和可审计为目标，覆盖文档摄取、租户权限、混合检索、引用溯源和离线评测。

## 当前阶段

- 项目状态：真实本地 Embedding、Hybrid RAG、CrossEncoder 与 100 题评测已就绪
- 架构设计：[系统架构](docs/architecture.md)
- 权限设计：[租户与文档访问控制](docs/access-control.md)
- 数据模型：[数据库模型](docs/database-model.md)
- 上传接口：[文档上传与基础解析](docs/upload-api.md)
- 向量索引：[Dense 索引设计](docs/dense-index.md)
- 安全检索：[安全 Dense 检索](docs/retrieval-api.md)
- 稀疏检索：[BM25 Sparse 检索](docs/sparse-retrieval.md)
- 混合检索：[Dense/Sparse Hybrid RRF](docs/hybrid-rrf.md)
- 重排阈值：[Cross-Encoder 重排与阈值对照](docs/reranking.md)
- 有证据问答：[有证据约束的问答 API](docs/qa-api.md)
- 引用校验：[引用契约与校验](docs/citation-validation.md)
- 评测基线：[端到端评测基线](docs/evaluation-baseline.md)
- 首周验收：[首周安全与数据基础报告](docs/week1-report.md)
- 第二周验收：[真实模型与 100 题消融报告](docs/week2-report.md)
- 逐文件导读：[项目正向导读](docs/project-walkthrough.md)

## 快速启动

```powershell
uv sync
uv run uvicorn atlasops.main:app --reload
```

打开 `http://127.0.0.1:8000/docs` 查看 API 文档，或访问 `/health` 检查服务。

## 项目数据

仓库包含一套原创、虚构的双租户种子数据，用于验证租户隔离、文档版本、表格问答、无答案拒答和评测证据引用。

- 2 个租户、6 个测试用户。
- 10 个文档版本，包含当前版本和历史版本。
- 100 道评测题，覆盖单跳、多跳、表格、版本、无答案和权限场景。
- 数据来源、版本关系和限制见 [数据卡](docs/data-card.md)。
- 题型修正与证据校验细节见 [数据质量专项](docs/data-quality-review.md)。

```powershell
uv run pytest tests/test_seed.py -q
uv run python -m atlasops.seed
```

## 项目路线图

- 文档摄取、版本管理和租户 ACL。
- Dense/BM25 混合检索与 Cross-Encoder 重排。
- 段落级引用、无答案拒答和多跳问题拆解。
- 150 题离线评测、检索质量分析和错误切片。
- 最小可用问答界面、检索 Trace 和发布文档。

## 设计原则

- 权限条件参与检索，不在生成后补救。
- 引用必须能够回到具体文档版本、页码和段落。
- 回答必须基于检索证据，无证据时拒答并提示缺少的信息。
- 每个性能优化都要有基线、指标和失败切片。
- 第三方项目和模型必须保留许可证与署名，不冒充原创。

