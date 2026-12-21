# 文档上传与基础解析

Day 4 实现了一条同步上传闭环：接收文件、计算 SHA-256、租户内去重、保存原始文件、解析 Markdown/TXT/PDF、建立 revision 和 ACL，并写入初步 chunk 与摄取任务。

## 接口

```text
POST /api/v1/documents/uploads
Content-Type: multipart/form-data
```

当前开发身份通过请求头传入：

```text
X-Atlas-Tenant-Id
X-Atlas-User-Id
X-Atlas-Groups: all,ops
X-Atlas-Role: employee
```

这些请求头只用于本地开发。上线前必须由 OIDC/API Gateway 验证身份，再生成服务端可信的 `UserContext`，不能接受客户端任意声明角色和用户组。

### 表单字段

| 字段 | 说明 |
|---|---|
| `file` | `.md`、`.markdown`、`.txt` 或 `.pdf` |
| `logical_document_id` | 跨版本稳定的逻辑文档 ID |
| `title` | 文档标题 |
| `acl_groups` | 逗号分隔的 ACL 组 |

上传者只能分配自己上下文拥有的组，防止通过上传操作提升其他组的访问权限。

### PowerShell 示例

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/v1/documents/uploads `
  -H "X-Atlas-Tenant-Id: tenant-acme" `
  -H "X-Atlas-User-Id: acme-ops-1" `
  -H "X-Atlas-Groups: all,ops,payments" `
  -F "file=@data/seed/corpus/acme/payment-502-playbook.md" `
  -F "logical_document_id=acme-payment-502" `
  -F "title=Payment API 502 Playbook" `
  -F "acl_groups=ops,payments"
```

### 响应

首次上传返回 201：

```json
{
  "revision_id": "rev_...",
  "logical_document_id": "acme-payment-502",
  "job_id": "job_...",
  "checksum": "64 位 SHA-256",
  "deduplicated": false,
  "chunk_count": 5,
  "media_type": "text/markdown"
}
```

同一租户再次上传相同内容返回 200，设置 `deduplicated=true`，复用已有 revision、job 和 chunk，不创建第三个副本。

## 处理链路

```text
UploadFile
  -> 20MB 大小检查
  -> 租户与 ACL 权限检查
  -> SHA-256
  -> 查询 tenant_id + checksum
  -> 解析文本
  -> 内容寻址保存原始文件
  -> 逻辑文档登记
  -> 旧 current revision 标记为历史
  -> 创建新 current revision、ACL、chunk、摄取任务
  -> 提交事务
```

## 解析器行为

### Markdown

- 识别 `#` 到 `######` 标题。
- 保留当前标题栈为 `heading_path`。
- 空行分隔的段落生成初步 chunk。
- Markdown 没有物理页码，因此 `page_start/page_end` 为空。

### TXT

- 使用 UTF-8 解码，支持 BOM。
- 空行分隔段落生成 chunk。
- 没有标题路径和页码。

### PDF

- 使用 pypdf 提取文本层。
- 每页一条或多条段落 chunk。
- `page_start/page_end` 保存实际页码。
- 加密 PDF 或没有文本层的扫描 PDF 返回解析错误；OCR 不在 21 天核心范围内。

## 内容寻址存储

默认根目录来自 `ATLASOPS_STORAGE_DIR`，示例值为 `local/storage`。文件布局：

```text
<tenant-id>/<checksum 前两位>/<checksum>.<suffix>
```

写入使用临时文件后原子替换。对象路径来自租户 ID、哈希和允许的扩展名，不接受客户端任意相对路径。

## revision 规则

- `tenant_id + checksum` 在数据库唯一。
- 同租户同内容只保存一个 revision。
- 新内容进入同一逻辑文档时，旧 current revision 先转为历史，再创建新 current。
- 当前 revision 的部分唯一索引防止事务遗漏切换。
- revision ID 由租户、逻辑文档 ID 和 checksum 确定性生成。

## 错误码

| 状态码 | 场景 |
|---:|---|
| 200 | 同一租户重复上传，返回已有结果 |
| 201 | 新 revision 解析并入库成功 |
| 403 | 上传者试图分配自己不具备的 ACL 组 |
| 409 | 并发写入触发数据库唯一约束 |
| 415 | 文件类型不受支持 |
| 422 | 空文件、超限、非法 UTF-8、PDF 无法解析或归类信息无效 |

## 当前限制

- 上传和解析仍是同步执行。
- 暂未拆分父子块，当前段落只是 Day 4 初步 chunk。
- 未实现队列、重试、任务查询 API 和独立对象存储。
- PDF 不支持 OCR。
- 开发身份头不能用于真实部署。

这些内容将在 Day 5 及其后继续完善。

