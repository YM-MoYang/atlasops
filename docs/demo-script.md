# AtlasOps v1.0.0 演示脚本

视频文件：[demo.webm](demo.webm)

规格：

```text
1280 × 720
约 25 秒
WebM / VP9
本地静音演示
```

## 0:00–0:04 项目定位

画面：AtlasOps v1.0.0 标题、能力标签。

旁白：

> AtlasOps 是一个面向研发运维团队的多租户企业 RAG 知识库。项目坚持 local-first、可复现、可审计，不包含自主 Agent 或外部工具写操作。

## 0:04–0:13 问答、证据与 Trace

画面：Web UI 聊天页面。

演示问题：

```text
How long are Acme production backups retained?
```

画面依次展示：

1. 用户问题气泡。
2. Grounded QA 回答状态。
3. 回答：`Production backups are retained for 35 days.`
4. 引用编号 `S1` 与证据卡。
5. `Acme Production Backup Policy` 原文高亮。
6. 阶段耗时：retrieval、evidence pack、citation validation。
7. 右侧未引用证据 `S2` 与引用契约。

旁白：

> 回答只能使用当前身份可访问且通过 current revision 复核的证据。引用可以回到具体文档、版本、页码和原文 span。提示注入内容会经过 XML 转义，不能伪造 system 指令。

## 0:13–0:20 文档上传与增量发布

画面：上传页面。

字段：

```text
文件: payment-502-playbook.md
逻辑文档 ID: acme-payment-502
标题: Payment API 502 Playbook
ACL: ops, payments
```

状态动画：

```text
queued -> running -> succeeded
```

旁白：

> 新 revision 上传后进入异步摄取，完成解析和父子块切分。发布前会再次检查 current 状态，再原子替换 Dense 索引；旧任务晚到不会覆盖新版本。失败任务会显示 error_message 并支持重试。

## 0:20–0:25 最终评测与发布

画面：最终指标卡。

```text
150 questions
Recall@5    0.9244
nDCG@5      0.9287
MRR         0.9538
Forbidden / stale leak  0
No-answer refusal       1.000
Permission refusal      1.000
External API cost       $0
110 automated tests
```

旁白：

> 最终 150 题真实模型评测中，安全泄露为零，外部 API 成本为零。项目已发布 v1.0.0，包含真实模型、Web UI、SSE Trace、完整评测和可复现文档。

## 现场演示替代步骤

如果需要在本地实时演示，而不是播放视频：

```powershell
uv sync
uv run python -m atlasops.final_evaluation --embedding-mode feature_hash
uv run pytest
uv run uvicorn atlasops.main:app --reload
```

然后打开 `http://127.0.0.1:8000/`。
