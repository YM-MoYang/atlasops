"""Static web UI routes for the local AtlasOps demonstration."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_FILE = STATIC_DIR / "index.html"

router = APIRouter(include_in_schema=False)


@router.get("/")
def index() -> FileResponse:
    return FileResponse(INDEX_FILE)


@router.get("/ui")
def ui() -> FileResponse:
    return FileResponse(INDEX_FILE)
