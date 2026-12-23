from fastapi.testclient import TestClient

from atlasops import __version__
from atlasops.main import app


def test_health() -> None:
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "atlasops"}
    assert __version__ == "1.0.0"
    assert app.version == "1.0.0"
