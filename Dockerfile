# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.11.3 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY migrations ./migrations
COPY src ./src
COPY data/seed ./data/seed

ARG INSTALL_ML=false
RUN if [ "$INSTALL_ML" = "true" ]; then \
      uv sync --frozen --no-dev --extra ml; \
    else \
      uv sync --frozen --no-dev; \
    fi

RUN useradd --create-home --shell /usr/sbin/nologin atlasops \
    && mkdir -p /data/storage \
    && chown -R atlasops:atlasops /app /data

USER atlasops
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "atlasops.main:app", "--host", "0.0.0.0", "--port", "8000"]
