"""Lightweight .env configuration loader with test-safe defaults."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def parse_dotenv_lines(content: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def load_dotenv(path: Path, *, override: bool = False) -> dict[str, str]:
    if not path.is_file():
        return {}
    parsed = parse_dotenv_lines(path.read_text(encoding="utf-8"))
    loaded: dict[str, str] = {}
    for key, value in parsed.items():
        if override or key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


def load_project_dotenv(*, force: bool = False) -> dict[str, str]:
    """Load the workspace .env file during interactive runs, never inside pytest."""

    if not force:
        if os.getenv("ATLASOPS_LOAD_DOTENV", "1").strip() == "0":
            return {}
        if "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules:
            return {}
    return load_dotenv(project_root() / ".env", override=False)
