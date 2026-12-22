# 多跳检索、去重与证据分组

> Day 16 扩展：多轮指代、冲突版本过滤和 20 题独立评测见 `multihop-evaluation.md`。

## Day 15 目标

在不引入自主 Agent 或外部工具循环的前提下，为比较题和包含两个事实面的问题增加确定性多跳检索能力：

1. 将原问题拆成可复现的子查询。
2. 通过现有 Hybrid + Rerank 链路分别召回。
3. 按 chunk 去重并使用路由级 RRF 融合。
4. 按逻辑文档分散最终证据，返回每个子查询的证据组。

该模块只改变检索组织方式，不绕过现有租户、ACL、current revision、有效期和上游分数阈值。

## 查询拆解

`RuleBasedQueryPlanner` 不调用大模型，避免离线评测不可复现：

- `compare A and B`、`difference between A and B`、`A versus B` 产生 `comparison_left/right` 路由。
- 协调问句中的 `and` 或分号产生 `aspect_left/right` 路由。
- 保留原问题作为 `original` 路由，防止拆解丢失上下文。
- 从全句提取命名实体和 `during/after/before/apply to` 上下文，补充到信息不足的一侧。
- 去除 `what/which/how ...`、`should ... monitored`、`apply` 等问句框架。
- 默认最多 4 条路由：原问题加最多 3 条子查询。

示例：

```text
原问题:
What are Acme's current production token interval and backup retention period?

路由:
1. original:
   What are Acme's current production token interval and backup retention period?
2. aspect_left:
   Acme's current production token interval
3. aspect_right:
   backup retention period Acme
```

## 多路召回与融合

`MultiHopRetrievalService` 包装现有的 `RerankRetrievalService`：

```text
query
  -> RuleBasedQueryPlanner
  -> route 1..N
  -> Hybrid + CrossEncoder recall (route_candidate_limit)
  -> chunk_id deduplication
  -> route-weighted RRF
  -> max_per_logical_document diversity
  -> final top_k + evidence groups
```

每条路由的候选贡献为：

```text
route_score(candidate) = route_weight / (rrf_k + route_rank)
```

同一 `chunk_id` 在多个路由中出现时只保留一次，并把各路由贡献相加。最终排序后默认每个逻辑文档只保留一个 child，parent 文本仍用于上下文扩展，从而让多个证据面获得独立位置。

默认配置：

```text
ATLASOPS_MULTIHOP_RRF_K=60
ATLASOPS_MULTIHOP_ROUTE_LIMIT=5
ATLASOPS_MULTIHOP_MAX_PER_DOCUMENT=1
ATLASOPS_MULTIHOP_MAX_ROUTES=4
```

## 证据分组 API

```text
POST /api/v1/retrieval/multihop/search
```

请求：

```json
{
  "query": "What change-control requirement and cache hit-rate threshold apply?",
  "top_k": 5
}
```

响应同时包含：

- `routes`：原问题和拆解后的子查询。
- `evidence_groups`：每条路由的独立命中、状态和路由贡献。
- `hits`：去重、RRF 融合、逻辑文档分散后的最终证据。

最终命中的 `retriever` 为 `multihop`，`component_scores` 记录 `route_1:original`、`route_2:aspect_left` 等来源、排名和融合前原始分数。每条路由仍由底层 `Hybrid+Rerank` 执行 ACL 与有效期过滤，因此证据组不会引入越权内容。

## 独立 Test 消融

使用真实本地 `BAAI/bge-m3` 与 `BAAI/bge-reranker-base`，在锁定的 31 题 Test 上比较：

| 模式 | Recall@5 | nDCG@5 | MRR | 回答率 | 误答 | Leak | p50 | p95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Hybrid + Rerank | 0.8478 | 0.8493 | 0.8696 | 0.8696 | 0 | 0 | 109.13 ms | 137.66 ms |
| MultiHop + Rerank | **0.8696** | **0.8794** | **0.9130** | **0.9130** | 0 | 0 | 61.72 ms | 218.66 ms |

6 道 `multi_hop` Test 切片：

| 模式 | 题数 | Recall@5 | nDCG@5 | MRR | 成功回答 |
|---|---:|---:|---:|---:|---:|
| Hybrid + Rerank | 6 | 0.7500 | 0.7555 | 0.8333 | 5 |
| MultiHop + Rerank | 6 | **0.8333** | **0.8710** | **1.0000** | **6** |

逐题变化：

- `q059`、`q061`、`q068`、`q069` 保持两个 gold evidence 完整召回。
- `q070` 从 `0.00` 提升到 `0.50`，至少找回了 cache 一侧证据。
- `q064` 仍为 `0.50`，canary 子查询未通过上游安全阈值；这说明拆解无法补回被底层阈值拒绝的候选。

延迟权衡：多路召回增加候选计算，p95 从 137.66 ms 上升到 218.66 ms。该数值是单机开发环境观测，不代表生产 SLA。

## 安全与边界

- 不调用 LLM 做规划，不使用隐藏工具或自主循环。
- 每条路由独立进入现有安全检索链路。
- 最终误答率、无答案拒答率、权限拒答率与越权泄露保持 Day 14 基线。
- 当前拆解器面向英文事实型比较题；复杂指代、多轮上下文和嵌套比较需要 Day 16 进一步扩展。
- 路由只是检索 Trace，不会改变用户身份、租户和 ACL 上下文。

## 验证

`tests/test_multihop.py` 覆盖：

- 比较题和协调问句的确定性拆解。
- 多路召回的 chunk 去重与路由贡献聚合。
- 同一逻辑文档的重复 child 限制。
- 多跳检索 API 的 `routes`、`evidence_groups` 和最终 `hits`。
- 真实种子环境 q057 同时召回 token policy 与 backup policy 两个文档。
- 非法配置、空问题和最大路由数校验。
