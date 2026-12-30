from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from atlasops import __version__
from atlasops.api.jobs import router as jobs_router
from atlasops.api.qa import router as qa_router
from atlasops.api.retrieval import router as retrieval_router
from atlasops.api.uploads import router as upload_router
from atlasops.config import load_project_dotenv
from atlasops.runtime import close_shared_qdrant_clients
from atlasops.web import STATIC_DIR
from atlasops.web import router as web_router

load_project_dotenv()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    load_project_dotenv()
    try:
        yield
    finally:
        close_shared_qdrant_clients()


app = FastAPI(
    title="AtlasOps API",
    description="Multi-tenant enterprise RAG knowledge base.",
    version=__version__,
    lifespan=_lifespan,
)
app.include_router(upload_router)
app.include_router(jobs_router)
app.include_router(retrieval_router)
app.include_router(qa_router)
app.include_router(web_router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/health")
def health() -> dict[str, str]:
    """Return the service health used by deployment and smoke tests."""
    return {"status": "ok", "service": "atlasops"}
