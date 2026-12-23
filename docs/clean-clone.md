# 干净克隆与复现验证

## 克隆

```powershell
git clone https://github.com/YM-MoYang/atlasops.git
cd atlasops
git checkout v1.0.0
```

## 同步环境

轻量开发与测试：

```powershell
uv sync
```

真实本地模型：

```powershell
uv sync --extra ml
```

## 验证命令

```powershell
uv run pytest
uv run ruff check .
uv run python -m atlasops.seed
uv run python -m atlasops.final_evaluation `
  --retriever all `
  --embedding-mode feature_hash
```

真实模型离线复跑：

```powershell
$env:HF_HOME='D:\AtlasOps\local\hf-cache'
$env:HF_HUB_OFFLINE='1'
$env:TRANSFORMERS_OFFLINE='1'
uv run python -m atlasops.final_evaluation `
  --retriever all `
  --embedding-mode sentence_transformers `
  --gpu-hourly-rate-usd 0.40
```

## 预期结果

- `110 passed`
- Ruff 无错误
- 种子校验：2 租户、6 用户、10 文档版本、100 核心题
- 最终评测：150 题，核心 100 + 多跳 20 + 扩展 30
- 外部 API 成本 `$0`
- 无禁止证据泄露、无旧版本泄露

## v1.0.0 发布前检查

发布检查覆盖：

1. 从 GitHub 默认分支重新克隆。
2. 使用干净的 `PYTHONPATH=<clone>/src` 运行全量测试。
3. 校验固定 100 题 Dev/Test 与最终 150 题组合。
4. 验证 README 命令、架构 SVG、数据卡、演示视频和 Release 资源。
5. 确认 `local/`、模型权重、虚拟环境、缓存和实验 JSON 未进入仓库。
