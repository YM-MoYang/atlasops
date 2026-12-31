# AtlasOps Web 产品界面说明（v2.0.0）

## 入口与启动

启动服务后访问 `http://127.0.0.1:8000/`（`/ui` 返回同一页面）。静态资源全部由 FastAPI 从 `src/atlasops/static/` 直接提供，无外部 CDN、字体或前端构建链：

```powershell
.\.venv\Scripts\python.exe -m atlasops.bootstrap
.\.venv\Scripts\uvicorn.exe atlasops.main:app --host 127.0.0.1 --port 8000
```

## 顶部身份栏

提供 7 个种子身份预设（含 `tenant_admin` 与 `employee` 角色）及自定义输入，写入：

```text
X-Atlas-Tenant-Id
X-Atlas-User-Id
X-Atlas-Groups
X-Atlas-Role
```

身份保存在 `localStorage`；切换身份时自动隔离并切换对应会话记录与文档管理视图。生产部署请切换 `ATLASOPS_AUTH_MODE=jwt` 并由认证网关注入 Bearer Token。

## 三个工作视图

### 1. 知识问答（`chatView`）

```text
用户输入 + 最近 10 轮 history
  -> POST /api/v1/qa/stream (SSE)
  -> live trace -> live token -> answer (citations, evidence, TTFT, usage, resolved_query) -> done
```

- 实时展示阶段耗时、`TTFT`、消耗 Token 数及中英多轮指代消解结果（`多轮消解：...`）。
- 回答中的 `[S1]` 与底部引用芯片均可点击，自动定位右侧证据卡并高亮 `<mark>` 对应原文片段。
- 对话历史按 `tenant::user` 持久化在 `localStorage`，刷新页面后自动恢复当前身份的最近对话与最后一次证据侧栏。
- 无权限或无证据时展示 `证据不足 · 已拒答`；引用校验未通过时 fail-closed 拦截。

### 2. 文档上传（`uploadView`）

- 支持拖拽或选择 `.md`、`.markdown`、`.txt` 与带文本层的 `.pdf`，调用 `POST /api/v1/documents/uploads` 并轮询 `GET /api/v1/ingestion-jobs/{job_id}`，失败时可点击重试（`POST .../retry`）。
- 展示 SHA-256 去重命中状态、父子块数量、任务尝试次数与耗时。

### 3. 文档管理与审计（`documentsView`）

- 调用 `GET /api/v1/documents` 展示当前租户且当前身份 ACL 有权访问的逻辑文档与完整版本树（无权限文档不暴露任何元数据）。
- 租户管理员（`tenant_admin`）可直接执行：
  - **回切历史版本**：`POST /api/v1/documents/{logical_document_id}/revisions/{revision_id}/activate`
  - **删除文档**：`DELETE /api/v1/documents/{logical_document_id}`
  - **对账索引**：`POST /api/v1/admin/reconcile`（检测并修复 DB 与 Qdrant 漂移）
- 右侧「租户审计日志」面板调用 `GET /api/v1/admin/audit-events` 实时展示租户级操作留痕（普通 `employee` 自动提示仅管理员可读）。

## 前端文件

| 文件 | 职责 |
|---|---|
| `static/index.html` | 顶部身份/角色栏、左侧导航与三大工作视图 |
| `static/styles.css` | 响应式样式、证据高亮、文档版本树与审计卡片样式 |
| `static/app.js` | 身份持久化、按身份隔离聊天历史、SSE 流式渲染与引用高亮跳转 |
| `static/upload.js` | 文档拖放上传、去重展示、任务轮询与重试 |
| `static/documents.js` | 文档/版本树渲染、版本回切、删除、索引对账与审计日志面板 |
| `web.py` | `/` 与 `/ui` 页面路由与静态目录常量 |

## 自动化与真实浏览器 E2E 验收

- 静态与接口契约测试：[tests/test_ui.py](../tests/test_ui.py) 验证 HTML 壳、3 个本地 JS 脚本（无外部 `https://`）、CSS 与关键路由绑定。
- 真实浏览器 E2E：[scripts/e2e_browser_verify.mjs](../scripts/e2e_browser_verify.mjs) 驱动无头 Edge CDP 连接真实后端 + DeepSeek，跑通 6 项端到端断言并录制实机演示视频 [docs/demo.webm](demo.webm)。
