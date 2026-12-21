from fastapi import FastAPI

from atlasops.api.uploads import router as upload_router

app = FastAPI(
    title="AtlasOps API",
    description="Multi-tenant enterprise RAG knowledge base.",
    version="0.1.0",
)
app.include_router(upload_router)


@app.get("/health")
def health() -> dict[str, str]:
    """Return the service health used by deployment and smoke tests."""
    return {"status": "ok", "service": "atlasops"}
