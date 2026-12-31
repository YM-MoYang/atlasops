# 干净克隆与复现验证（v2.0.0）

## 克隆

```powershell
git clone https://github.com/YM-MoYang/atlasops.git
cd atlasops
git checkout v2.0.0
```

## 同步环境

轻量开发与测试：

```powershell
uv sync --frozen
```

真实本地检索模型（`BAAI/bge-m3` + `BAAI/bge-reranker-base`）：

```powershell
uv sync --frozen --extra ml
```

## 离线自动化验证命令

```powershell
uv lock --check
uv run pytest -v
uv run ruff check .
uv run python -m atlasops.seed
uv run python -m atlasops.final_evaluation `
  --retriever all `
  --embedding-mode feature_hash
node --check src/atlasops/static/app.js
node --check src/atlasops/static/upload.js
node --check src/atlasops/static/documents.js
```

## 真实模型与本地零外部服务启动

```powershell
Copy-Item .env.example .env
# 在本地 .env 中填入 ATLASOPS_LLM_API_KEY（如 DeepSeek 官方 sk-...）
uv run python -m atlasops.bootstrap
uv run uvicorn atlasops.main:app --host 127.0.0.1 --port 8000
```

真实模型评测与红队复跑（需本地 `local/hf-cache` 模型缓存与 `.env` 中的 LLM Key）：

```powershell
uv run python -m atlasops.llm_evaluation --sample-size 36 --embedding-mode sentence_transformers --generation-mode openai_compatible
uv run python -m atlasops.redteam_evaluation --embedding-mode sentence_transformers --generation-mode openai_compatible
uv run python -m atlasops.public_benchmarks --task all --embedding-mode sentence_transformers --generation-mode openai_compatible
```

## 预期结果

- `140 passed`（含 Alembic 全部 4 个迁移回放）
- `ruff check .` 零错误、`uv lock --check` 通过、3 个前端 JS 语法零错误
- 种子校验：2 租户、6 用户、10 文档版本、100 核心题
- 150 题检索基线：Forbidden Leak `0`、Stale Leak `0`
- GitHub Actions CI（[.github/workflows/ci.yml](../.github/workflows/ci.yml)）在云端 Ubuntu 环境全绿通过
- `local/`、`.env`、模型权重、公开数据集、虚拟环境与实验 JSON 均不进入仓库
