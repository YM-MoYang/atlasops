from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from atlasops import __version__
from atlasops.api.admin import router as admin_router
from atlasops.api.jobs import router as jobs_router
from atlasops.api.qa import router as qa_router
from atlasops.api.retrieval import router as retrieval_router
from atlasops.api.uploads import router as upload_router
from atlasops.config import load_project_dotenv
from atlasops.db.session import get_engine
from atlasops.metrics import METRICS
from atlasops.runtime import close_shared_qdrant_clients, get_shared_qdrant_client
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
app.include_router(admin_router)
app.include_router(web_router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/health")
def health() -> dict[str, str]:
    """Return the service liveness used by deployment and smoke tests."""
    return {"status": "ok", "service": "atlasops"}


@app.get("/readyz")
def readiness() -> JSONResponse:
    """Verify database and Qdrant readiness for container orchestrators."""
    checks: dict[str, str] = {}
    ready = True
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as error:
        ready = False
        checks["database"] = f"error: {type(error).__name__}"

    try:
        get_shared_qdrant_client().get_collections()
        checks["qdrant"] = "ok"
    except Exception as error:
        ready = False
        checks["qdrant"] = f"error: {type(error).__name__}"

    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "service": "atlasops",
            "checks": checks,
        },
    )


@app.get("/metrics")
def metrics() -> PlainTextResponse:
    """Expose Prometheus-format operational counters and latency summaries."""
    return PlainTextResponse(
        content=METRICS.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
