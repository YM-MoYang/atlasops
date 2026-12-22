# Day 16：多轮指代、证据融合、版本冲突与 20 题多跳评测

## 目标与边界

在 Day 15 的确定性多跳检索之上补齐三项能力：

1. 多轮对话中的代词与省略问法解析。
2. 路由证据融合、逻辑文档分散和冲突版本过滤。
3. 可重复运行的 20 道新增多跳评测集。

这些能力仍属于确定性 RAG 检索基础设施，不使用自主 Agent、LLM 规划或外部工具循环。

## 独立 20 题评测集

为避免改变 Day 14 已锁定的 100 题 69/31 Dev/Test 划分，新增题放在：

```text
data/seed/multihop_questions.jsonl
```

| 子集 | 题数 | 题号 | 主要验证点 |
|---|---:|---|---|
| 跨文档证据融合 | 8 | q101～q108 | 比较/双事实问题召回两个 current 文档 |
| 多轮指代 | 6 | q109～q114 | 代词、that 和 `What about ...` 省略问法 |
| 版本冲突 | 6 | q115～q120 | 使用 current token policy，拒绝旧 90 天版本 |

加载时会校验：

- 用户、租户和文档 revision 是否存在。
- gold evidence、forbidden evidence 与 stale evidence 的租户和权限一致性。
- gold evidence 必须是 current revision。
- stale evidence 必须是非 current 且用户 ACL 可访问，确保它代表真实的版本冲突，而不是权限隔离。
- 新增题 ID 不得与原有 100 题重复。

## 多轮指代解析

`ConversationQueryResolver` 不调用大模型，规则包括：

- 检测 `it/they/them/this/that/these/those` 等指代。
- 检测 `What about ...`、`How about ...` 省略问法。
- 从最近的上一轮问题中提取焦点短语，去掉问句前缀和常见谓语。
- 代词替换为焦点短语；省略问法在问句中加入焦点上下文。
- 没有指代或省略时保持原问题不变。

示例：

```text
历史:
How long are Acme production backups retained?

当前:
How are they encrypted?

改写:
How are Acme production backups encrypted?
```

多轮检索接口：

```text
POST /api/v1/retrieval/conversation/search
```

请求增加可选 `history` 字段，响应包含：

- `original_query`
- `resolved_query`
- `resolution`：`unchanged`、`pronoun_resolution` 或 `elliptical_context`
- `history_used`
- 多跳路由、证据组、融合证据和最终命中

## 证据融合与冲突版本

每个子查询先独立经过现有 Hybrid + Rerank 链路，随后执行：

1. 用数据库再次确认候选 revision 属于当前租户且 `is_current=true`。
2. 丢弃非 current revision，并在 `rejected_stale_revision_ids` 中保留审计信息。
3. 按 `chunk_id` 去重，使用路由级 RRF 合并分数。
4. 每个逻辑文档保留一个 child，parent 继续作为上下文。
5. 生成 `fused_evidence`，记录逻辑文档、revision、chunk、分数和支持该证据的路由。

因此，同一逻辑文档的旧版本即使分数更高，也不能进入最终证据或引用候选。

## 可重复评测

离线快速基线：

```powershell
.\.venv\Scripts\python.exe -m atlasops.multihop_evaluation `
  --retriever all `
  --embedding-mode feature_hash
```

真实本地模型：

```powershell
$env:HF_HOME='D:\AtlasOps\local\hf-cache'
$env:HF_HUB_OFFLINE='1'
$env:TRANSFORMERS_OFFLINE='1'
.\.venv\Scripts\python.exe -m atlasops.multihop_evaluation `
  --retriever all `
  --embedding-mode sentence_transformers
```

`--retriever` 支持：

```text
hybrid_rerank
multihop
conversation_multihop
all
```

## 真实模型结果

环境：本地 `BAAI/bge-m3` + `BAAI/bge-reranker-base`，离线 GPU，20 道新增题、`top_k=5`。

| 模式 | Recall@5 | nDCG@5 | MRR | 完整双证据覆盖率 | 多文档率 | p50 | p95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Hybrid + Rerank | 0.8000 | 0.8113 | 0.8500 | 0.7500 | 0.7500 | 57.62 ms | 108.44 ms |
| MultiHop | 0.8000 | 0.7920 | 0.8250 | 0.7500 | 0.7500 | 165.74 ms | 181.30 ms |
| Conversation + MultiHop | **0.9500** | **0.9420** | **0.9750** | **0.9000** | **0.9000** | 162.83 ms | 180.09 ms |

多轮指代 6 题切片：

| 模式 | Recall@5 | nDCG@5 | 完整双证据覆盖率 |
|---|---:|---:|---:|
| Hybrid + Rerank | 0.4167 | 0.4355 | 0.3333 |
| MultiHop | 0.4167 | 0.4355 | 0.3333 |
| Conversation + MultiHop | **0.9167** | **0.9355** | **0.8333** |

版本冲突 6 题切片：

- 三种模式 Recall@5、完整双证据覆盖率均为 `1.0000`。
- `conversation_multihop` 的旧版本泄露为 `0`。
- 路由融合阶段额外执行数据库 current-revision 复核。

参考解析率：

- `conversation_multihop` 对 6 道带历史问题全部触发并完成改写：`1.0000`。
- Hybrid 与普通 MultiHop 不使用历史：`0.0000`。

## 剩余失败

- `q104`：缺少 release checklist 一侧证据。
- `q111`：多轮改写正确补入 Globex 与 cache threshold，但 canary duration 子查询仍未通过上游阈值，只召回 cache 文档。

两题都属于上游候选安全阈值导致的漏召回，不是旧版本泄露或权限绕过。

## 验证

- `tests/test_conversation.py`：代词、省略问法和历史传递。
- `tests/test_multihop.py`：冲突版本在融合阶段被拒绝。
- `tests/test_multihop_evaluation.py`：20 题校验、可重复结果、旧版本零泄露。
- 现有 100 题与 69/31 划分保持不变。
