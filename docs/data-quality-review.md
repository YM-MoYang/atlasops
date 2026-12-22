# Day 2 数据质量专项导读

本文对应 2026-12-08 的种子数据与评测集验收工作，重点是题型分类、证据一致性和可重复统计。

## 1. q014 的题型修正

`data/seed/questions.jsonl` 第 14 行把 q014 从 `multi_hop` 改为 `table`。

问题内容是：

> Compare domestic and cross-border payment fee rates.

标准答案来自 `globex-fee-policy-r1` 中同一张费率表。它需要比较两个数值，但不需要跨文档检索，因此应归为表格题。多跳题应依赖至少两个文档证据，不能只按问题中是否出现“compare”来判断。

修正后的题型分布：

```text
single_hop: 10
multi_hop: 4
table: 4
version: 3
no_answer: 4
permission: 5
total: 30
```

## 2. 加载器的新增约束

`src/atlasops/seed.py` 第 195 行先验证：

```text
answerable == bool(expected_evidence)
```

它保证可回答问题必须有标准证据，不可回答问题没有标准证据。

第 197～200 行增加多跳题规则：

```python
if (
    question.category is QuestionCategory.MULTI_HOP
    and len(question.expected_evidence) < 2
):
    raise ValueError(...)
```

这条规则防止单文档题目污染多跳指标。

第 201～204 行约束权限题：

- 必须标记为不可回答。
- 必须至少有一个 `forbidden_evidence`。

权限题仅“回答不出来”还不够。测试必须明确哪份无权文档不能进入结果。

第 205～209 行约束无答案题：

- 不能有标准证据。
- 不能有禁止证据。

无答案题表示知识库确实没有答案，不是用户无权访问，也不是检索到了不能用的文档。

## 3. 证据真实性检查

第 212～219 行遍历标准证据和禁止证据：

- revision 必须真实存在。
- 文档租户必须与提问用户租户一致。

第 220～239 行继续验证：

- 标准证据必须是当前 revision。
- 提问用户必须能访问标准证据。
- 禁止证据必须确实不能访问。

这里复用了 `evaluate_document_access`，而不是在数据测试里另写一套 ACL 逻辑。这样数据校验与线上访问判断共享同一安全规则。

## 4. 可执行统计命令

`src/atlasops/seed.py` 第 250～262 行提供模块入口：

```powershell
uv run python -m atlasops.seed
```

它先调用 `load_seed_pack()`，因此统计命令本身也是一次全量数据校验。任何无效租户组、路径、revision、答案或证据都会在打印统计之前报错。

当前输出：

```text
tenants: 2
users: 6
document revisions: 10
questions: 100
  multi_hop: 19
  no_answer: 9
  permission: 15
  single_hop: 35
  table: 14
  version: 8
```

## 5. 测试对应关系

`tests/test_seed.py` 第 68～80 行新增多跳题证据数量测试：

```python
assert all(
    len(question.expected_evidence) >= 2 for question in multi_hop_questions
)
```

完整的 17 个测试覆盖：

- 健康接口。
- ACL 允许与拒绝。
- 租户管理员不能绕过 ACL。
- 时区与有效期校验。
- 租户、用户、revision 和问题 ID 唯一性。
- 六类问题都存在。
- 每个逻辑文档只有一个当前 revision。
- 权限题的禁止证据不可访问。
- 无答案题没有标准证据。
- 多跳题至少有两个文档证据。

## 6. 数据卡

`docs/data-card.md` 记录：

- 数据目的和范围。
- 2 个租户、6 个用户、10 个文档 revision 和 100 道题。
- token 政策的当前版本与历史版本。
- 六类问题的最终分布。
- 合成数据来源和安全声明。
- 当前限制及验证命令。

## 7. 建议复阅顺序

1. 阅读 `data/seed/questions.jsonl` 第 11～18 行，观察多跳与表格题的差异。
2. 阅读 `src/atlasops/seed.py` 第 188～248 行，按检查顺序阅读。
3. 阅读 `tests/test_seed.py` 第 35～80 行，与加载器规则一一对应。
4. 运行 `.\.venv\Scripts\python.exe -m atlasops.seed`。
5. 阅读 `docs/data-card.md`，核对统计输出和限制说明。

## 8. 自检问题

1. 为什么 q014 不是多跳题？
2. 为什么多跳题必须至少有两条文档证据？
3. 权限题为什么不能只写“无法回答”？
4. 无答案题为什么不能包含禁止证据？
5. 为什么标准证据必须同时满足“当前版本”和“用户可访问”？
6. 为什么统计命令必须先执行完整加载校验？
7. 新增规则如何防止多跳指标和权限指标失真？

