# AtlasOps v2.0.0 真实实机演示与浏览器 E2E 说明

`docs/demo.webm`（`1280×720`、`VP9`、2,174 帧、约 2.49 MB）为 **真实运行后端 + 真实本地 CUDA 模型 + 真实 DeepSeek API + 真实无头 Edge CDP 浏览器** 自动执行端到端测试时同步录制的实机画面（已彻底替换 `v1.0.0` 的 Canvas 模拟动画）。

## 录屏与 E2E 覆盖的 6 个真实场景

1. **服务在线检查（`load_app_and_health`）**：访问真实 `http://127.0.0.1:8011/`，校验右上角绿点 `服务在线`。
2. **中文原生流式问答 + 引用跳转高亮（`chinese_streaming_qa_and_citation_jump`）**：`Acme · Ops Admin` 提问“Acme 生产环境备份保留多久？”，真实 `deepseek-chat` 原生流式输出带 `[S1]` 标记的中文答案（展示真实 `TTFT`、`total_tokens` 与阶段耗时），点击 `[S1]` 定位右侧证据卡并高亮英文原句 `<mark>`。
3. **中文多轮指代消解（`chinese_multiturn_coreference`）**：追问“它的恢复演练周期是多久？”，展示 `多轮消解` 改写结果并准确返回季度恢复演练结论与引用。
4. **刷新页面对话持久化（`chat_history_persists_across_reload`）**：触发真实浏览器 `Page.reload`，验证当前 `(tenant, user)` 会话的 2 轮对话自动恢复。
5. **多租户 ACL 权限拒答（`acl_refusal_as_acme_sales`）**：顶部身份切换为 `Acme · Sales`（自动隔离并切换会话），再问同一问题返回 `证据不足 · 已拒答` 且证据数 `0`。
6. **文档管理、索引对账与审计日志（`document_management_reconcile_and_audit_log`）**：切回 `Acme · Ops Admin` 进入「文档管理」页，查看 4 篇逻辑文档 / 5 个版本（含 `acme-token-policy` 当前 `r2` 与历史 `r1`），点击「对账索引」并在右侧「租户审计日志」实时展示 `reconcile_index` 留痕。

## 复现命令

脚本位置：[scripts/e2e_browser_verify.mjs](../scripts/e2e_browser_verify.mjs)。先启动 `uvicorn atlasops.main:app --port 8011` 与带 `--remote-debugging-port=9231` 的 Edge/Chrome，再运行：

```powershell
$env:ATLASOPS_E2E_URL = "http://127.0.0.1:8011"
$env:ATLASOPS_CDP_URL = "http://127.0.0.1:9231"
$env:ATLASOPS_DEMO_OUT = "D:\AtlasOps\docs\demo.webm"
node scripts/e2e_browser_verify.mjs
```
