# SSE 问答流与阶段 Trace

## 问答 SSE 接口

```text
POST /api/v1/qa/stream
Accept: text/event-stream
```

请求与普通问答一致：

```json
{
  "question": "How should payment be rolled back?",
  "top_k": 5
}
```

响应为 `text/event-stream`，并携带：

```text
Cache-Control: no-cache
Connection: keep-alive
X-Accel-Buffering: no
```

SSE 事件顺序：

```text
event: trace
data: {"stage":"retrieval","status":"ok","duration_ms":12.4,"details":{...}}

event: trace
data: {"stage":"evidence_pack",...}

event: trace
data: {"stage":"generation",...}

event: trace
data: {"stage":"citation_validation",...}

event: token
data: {"text":"Rollback the previous "}

event: answer
data: {"question":"...","answer":"...","citations":[...],"evidence":[...],"trace":[...]}

event: done
data: {"status":"complete","duration_ms":...}
```

异常时输出：

```text
event: error
data: {"detail":"...","error_type":"..."}

event: done
data: {"status":"failed","duration_ms":...}
```

空白问题在建立流之前返回 HTTP 422，不使用 SSE 隐藏参数错误。

## Trace 契约

每个 `TraceSpan` 包含：

| 字段 | 说明 |
|---|---|
| `stage` | `retrieval`、`evidence_pack`、`generation`、`citation_validation` 或 `total` |
| `status` | 该阶段结果，如 `ok`、`empty`、`valid`、`invalid`、`error` |
| `duration_ms` | 阶段耗时，毫秒，保留 3 位小数 |
| `details` | 可审计的阶段元数据 |

当前阶段元数据：

- `retrieval`：`top_k`、hits、revisions。
- `evidence_pack`：passages、context_chars、max_context_chars。
- `generation`：model、answer_chars、generated_citations。
- `citation_validation`：valid_citations、errors。
- `total`：执行的阶段数量。

`POST /api/v1/qa/answer` 的非流式响应也包含相同的 `trace[]`，因此现有调用方和 UI 不依赖 SSE 也可以定位每个阶段耗时。

## 无证据与校验失败

- 检索为空时：生成 `retrieval(empty)` Trace，直接返回 `insufficient_evidence`，不会调用生成器。
- 证据包为空时：返回 `insufficient_evidence`。
- 生成器抛错时：先产生 `generation(error)` Trace，SSE 再输出 `error` 与 `done(failed)`。
- 引用校验失败时：产生 `citation_validation(invalid)`，最终回答为 `citation_validation_failed`，不会暴露未校验答案。

## 前端展示

D17 的聊天界面已在每条回答下展示阶段耗时，例如：

```text
retrieval 12.3ms · evidence_pack 0.1ms · generation 2.4ms · citation_validation 0.1ms · total 15.0ms
```

当前 UI 使用非流式 `/api/v1/qa/answer` 获取完整 `trace[]`，SSE 端点供支持事件流的浏览器客户端或网关接入。

## 流式边界

当前生成器是同步、整段返回的 `GenerationProvider`，因此：

- 检索、证据包、生成、校验的 Trace 事件按真实阶段完成时间发送。
- 最终答案由 SSE 适配器切成小片段发送 `token` 事件。
- 这不是底层 LLM tokenizer 的原生逐 token 流；接入流式 LLM 后可以替换适配器，同时保持事件契约不变。

## 摄取任务状态与失败原因

`GET /api/v1/ingestion-jobs/{job_id}` 与 retry 接口返回：

| 字段 | 说明 |
|---|---|
| `status` | `queued`、`running`、`succeeded`、`failed` |
| `attempts` | worker 执行次数 |
| `error_message` | 失败原因，最长保留 2000 字符 |
| `started_at` / `completed_at` | 开始与结束时间 |
| `duration_ms` | 开始到结束的耗时；未开始或未结束为 `null` |

上传 UI 展示任务步骤、attempts、耗时与错误原因；失败任务可以调用 retry 重新进入 queued。

## 测试

`tests/test_qa.py` 覆盖：

- 非流式回答的完整 Trace 顺序与阶段耗时。
- 无证据回答只包含 retrieval 与 total。
- SSE 的 `trace -> token -> answer -> done` 契约。
- 流式 token 拼接后与最终 answer 完全一致。
- 空白问题在建立 SSE 前返回 422。

`tests/test_uploads.py` 覆盖成功任务 duration、失败任务 error_message 和 retry 后 duration 重置。
