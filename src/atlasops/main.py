from fastapi import FastAPI

from atlasops.api.jobs import router as jobs_router
from atlasops.api.qa import router as qa_router
from atlasops.api.retrieval import router as retrieval_router
from atlasops.api.uploads import router as upload_router

app = FastAPI(
    title="AtlasOps API",
    description="Multi-tenant enterprise RAG knowledge base.",
    version="0.1.0",
)
app.include_router(upload_router)
app.include_router(jobs_router)
app.include_router(retrieval_router)
app.include_router(qa_router)


@app.get("/health")
def health() -> dict[str, str]:
    """Return the service health used by deployment and smoke tests."""
    return {"status": "ok", "service": "atlasops"}
