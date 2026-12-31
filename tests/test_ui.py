from __future__ import annotations

from fastapi.testclient import TestClient

from atlasops.main import app


def test_root_and_ui_serve_application_shell() -> None:
    client = TestClient(app)

    root = client.get("/")
    alias = client.get("/ui")

    assert root.status_code == 200
    assert alias.status_code == 200
    assert "text/html" in root.headers["content-type"]
    assert "AtlasOps · Enterprise RAG" in root.text
    assert 'id="chatView"' in root.text
    assert 'id="evidenceList"' in root.text
    assert 'id="uploadForm"' in root.text
    assert 'id="documentsView"' in root.text
    assert 'id="documentsList"' in root.text
    assert 'id="auditList"' in root.text
    assert 'src="/static/app.js"' in root.text
    assert 'src="/static/upload.js"' in root.text
    assert 'src="/static/documents.js"' in root.text
    assert alias.text == root.text


def test_static_assets_are_local_and_wire_required_endpoints() -> None:
    client = TestClient(app)

    css = client.get("/static/styles.css")
    javascript = client.get("/static/app.js")
    upload_javascript = client.get("/static/upload.js")
    docs_javascript = client.get("/static/documents.js")

    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert ".evidence-card" in css.text
    assert ".doc-card" in css.text
    assert javascript.status_code == 200
    assert "javascript" in javascript.headers["content-type"]
    assert "/api/v1/qa/stream" in javascript.text
    assert "questionHistory" in javascript.text
    assert "X-Atlas-Role" in javascript.text
    assert "focusEvidence" in javascript.text
    assert "https://" not in javascript.text
    assert upload_javascript.status_code == 200
    assert "javascript" in upload_javascript.headers["content-type"]
    assert "/api/v1/documents/uploads" in upload_javascript.text
    assert "/api/v1/ingestion-jobs/" in upload_javascript.text
    assert "https://" not in upload_javascript.text
    assert docs_javascript.status_code == 200
    assert "javascript" in docs_javascript.headers["content-type"]
    assert "/api/v1/documents" in docs_javascript.text
    assert "/api/v1/admin/reconcile" in docs_javascript.text
    assert "/api/v1/admin/audit-events" in docs_javascript.text
    assert "https://" not in docs_javascript.text
