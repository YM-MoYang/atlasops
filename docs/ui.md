# AtlasOps 最小问答与文档上传界面

## 入口

启动服务后访问：

```text
http://127.0.0.1:8000/
```

`/ui` 返回同一页面。静态资源全部由 FastAPI 从包内 `src/atlasops/static/` 提供，不依赖外部 CDN、字体、Node 构建或前端框架，便于离线复刻和求职演示。

```powershell
uv run uvicorn atlasops.main:app --reload
```

## 页面结构

界面由左侧导航、顶部开发身份栏和两个工作视图组成。

### 知识问答

```text
问题输入
  -> POST /api/v1/qa/answer
  -> AnswerResponse.answer
  -> AnswerResponse.citations
  -> AnswerResponse.evidence
```

- 用户提交问题后显示对话气泡与检索加载态。
- 回答展示引用编号、引用文档和状态标签。
- 无证据时展示 `insufficient_evidence` 拒答；引用校验失败时展示拒绝状态，不展示未校验答案。
- 清空对话会同时清空消息和右侧证据。

### 证据侧栏与引用跳转

QA 响应中的 `evidence[]` 包含：

| 字段 | 用途 |
|---|---|
| `source_id` | `S1`、`S2` 等稳定引用编号 |
| `logical_document_id` / `revision_id` | 文档与版本定位 |
| `chunk_id` / `parent_chunk_id` | 原文块定位 |
| `score` | 检索分数 |
| `text` | 本轮可用的证据文本 |
| `page_start` / `page_end` | 页码 |
| `heading_path` | 章节路径 |
| `cited` | 是否被当前回答引用 |

点击回答中的 `[S1]` 或 `S1 · document-id` 引用按钮时，页面会：

1. 在右侧定位 `source_id` 对应的证据卡。
2. 平滑滚动到该卡片。
3. 添加高亮边框并标记为聚焦状态。
4. 在证据文本中高亮引用 `quote` 对应的原文片段。

因此引用不是装饰编号，可以回到具体租户文档、版本、页码、章节和原文。

### 文档上传

上传表单调用：

```text
POST /api/v1/documents/uploads
GET  /api/v1/ingestion-jobs/{job_id}
POST /api/v1/ingestion-jobs/{job_id}/retry
```

表单字段：

- 文件：`.md`、`.markdown`、`.txt` 或带文本层 `.pdf`。
- `logical_document_id`：跨版本稳定的逻辑文档 ID。
- `title`：文档标题。
- `acl_groups`：逗号分隔的访问组。

上传后展示 revision、job、checksum、父块/子块数量和任务进度：

```text
queued -> running -> succeeded
                  -> failed -> retry
```

失败任务显示 `error_message` 与重试按钮；SHA-256 重复上传显示去重结果并复用现有任务，不制造新的 revision。

## 开发身份

顶部身份栏提供六个种子用户预设，并把以下开发期身份写入请求头：

```text
X-Atlas-Tenant-Id
X-Atlas-User-Id
X-Atlas-Groups
```

身份保存在浏览器 `localStorage`，刷新页面后保留。该功能仅用于本地演示；生产部署必须由 OIDC 或 API Gateway 注入可信身份，浏览器不能自行声明租户和 ACL 组。

## 前端文件

| 文件 | 职责 |
|---|---|
| `static/index.html` | 语义化页面结构、聊天/上传视图和表单 |
| `static/styles.css` | 响应式视觉样式、证据卡、进度与引用高亮 |
| `static/app.js` | 身份、连接状态、聊天、引用跳转和证据侧栏 |
| `static/upload.js` | 文件选择/拖放、上传请求、任务轮询和重试 |
| `web.py` | `/`、`/ui` 页面响应和静态路径常量 |

`app.js` 仅向 `upload.js` 暴露冻结的 `AtlasCore` 对象，不引入全局业务状态。

## 测试

`tests/test_ui.py` 验证：

- `/` 与 `/ui` 返回完整应用壳。
- HTML 包含聊天、证据侧栏、上传表单和全部静态脚本。
- CSS 与两个 JS 静态资源返回正确内容类型。
- 页面连接真实问答、上传和任务状态接口。
- 静态资源不依赖外部 HTTPS CDN。

`tests/test_qa.py` 额外验证 `AnswerResult.evidence` 与 API `evidence[]` 的 `S1`、版本和 `cited` 标记。

## 当前边界

- 这是单页最小演示界面，不是完整管理系统。
- 对话消息保存在浏览器当前页面；刷新后只保留身份，不持久化聊天历史。
- 上传页面不提供文档列表、删除或版本对比；这些能力可复用现有 API 继续扩展。
- QA 表单调用 `GroundedQAService`；多轮检索接口已独立提供给后续接入。
- 前端无构建步骤，仍通过 API 契约测试与静态资源冒烟测试验证。
