# 引用契约与校验

Day 9 将引用从“source_id 存在”升级为可定位、可复核的结构化证据。

## 模型输出契约

生成模型必须返回：

```json
{
  "answer": "Rollback the previous payment release.",
  "citations": [
    {
      "source_id": "S1",
      "quote": "Rollback the previous payment release."
    }
  ]
}
```

`quote` 必须逐字来自本轮提供的证据，不能生成改写后的“引文”，也不能引用本轮证据之外的 source。

## 校验顺序

`CitationValidator` 对模型返回结果执行：

1. 至少存在一条 citation。
2. `source_id` 必须属于本轮安全检索证据。
3. `quote` 去除首尾空白后不少于 8 字符。
4. `quote` 必须存在于本轮提供给模型的证据文本。
5. `quote` 必须存在于检索命中对应的数据库 parent 或 child 文本。
6. 计算精确原文字符 span：`evidence_start`、`evidence_end`。
7. 从可信 `RetrievedChunk` 写入 chunk、parent、逻辑文档、revision 和页码定位。
8. 计算答案与已校验引文的词法支持度，默认阈值 0.2。

空白差异会折叠后定位，但大小写和实际文字内容必须一致。返回的 `quote` 使用数据库原文，而不是模型的裁剪文本。

## 返回的引用字段

```json
{
  "source_id": "S1",
  "chunk_id": "rev:child",
  "parent_chunk_id": "rev:parent",
  "logical_document_id": "payment-runbook",
  "revision_id": "rev",
  "page_start": 2,
  "page_end": 3,
  "heading_path": ["Runbook", "Rollback"],
  "quote": "Rollback the previous payment release.",
  "evidence_field": "parent",
  "evidence_start": 17,
  "evidence_end": 55
}
```

`evidence_field` 为 `parent` 或 `child`，span 是相对于该字段完整文本的 Python 字符偏移。

## 失败即拒答

只要出现以下任一情况，整条模型答案都不会返回：

- 无 citation。
- 任意 source_id 不存在。
- 任意 quote 太短。
- 任意 quote 不在 prompt 证据中。
- 任意 quote 不在数据库证据中。
- 答案与所有有效引文的词法支持度不足。

此时状态为：

```text
citation_validation_failed
```

响应中的 answer 使用固定拒绝文本，citations 为空，model 为空，`validation_errors` 给出稳定错误码。

## 错误码

| 错误码 | 含义 |
|---|---|
| `citations_required` | 没有返回引用 |
| `unknown_source_id:Sx` | source 不在本轮证据 |
| `quote_too_short:Sx` | 引文少于最小长度 |
| `quote_not_in_evidence:Sx` | 引文不在提供给模型的证据 |
| `quote_not_in_stored_evidence:Sx` | 引文无法定位到数据库原文 |
| `answer_not_supported_by_quotes` | 答案与引文词法支持不足 |
| `no_retrieval_evidence` | 检索阶段没有证据 |

错误信息只包含 source ID 和错误类型，不包含敏感原文。

## 支持度边界

当前支持度是确定性词法基线：

```text
答案 token 与已校验 quote token 的交集 / 答案 token 数
```

它能拒绝完全无关答案，但不等价于自然语言蕴含判断。Day 10 之后可以在保持结构和 span 校验不变的前提下，增加模型 entailment 或人工评审。

## 测试覆盖

`tests/test_citations.py` 验证有效 span、空白规范化、未知 source、伪造 quote、短 quote、无关答案和缺失引用。

`tests/test_generation.py` 与 `tests/test_qa.py` 验证模型 JSON 契约、拒绝时隐藏生成内容、HTTP 响应字段和定位元数据。

