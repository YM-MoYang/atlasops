from fastapi import FastAPI

app = FastAPI(
    title="AtlasOps API",
    description="Multi-tenant enterprise RAG knowledge base.",
    version="0.1.0",
)


@app.get("/health")
def health() -> dict[str, str]:
    """Return the service health used by deployment and smoke tests."""
    return {"status": "ok", "service": "atlasops"}

