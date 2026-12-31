from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from atlasops.access import UserContext
from atlasops.api.dependencies import get_conversational_retrieval_service
from atlasops.conversation import (
    ConversationalRetrievalService,
    ConversationQueryResolver,
)
from atlasops.main import app
from atlasops.multihop import MultiHopRetrievalService
from atlasops.retrieval import RetrievalCandidate, RetrievalResult

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def context() -> UserContext:
    return UserContext(
        tenant_id="tenant-a",
        user_id="user-1",
        groups=frozenset({"all", "ops"}),
    )


def candidate(chunk_id: str, text: str) -> RetrievalCandidate:
    return RetrievalCandidate(
        chunk_id=chunk_id,
        parent_chunk_id=f"{chunk_id}:parent",
        logical_document_id=f"doc-{chunk_id}",
        revision_id=f"rev-{chunk_id}",
        score=0.9,
        text=text,
        parent_text=text,
        page_start=1,
        page_end=1,
        heading_path=("Policy",),
        retriever="reranked",
    )


class RecordingRetriever:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def search(
        self,
        _context: UserContext,
        query: str,
        *,
        top_k: int,
        at: datetime,
    ) -> RetrievalResult:
        self.queries.append(query)
        hit = candidate("backup", "Backups use AES-256.")
        return RetrievalResult(query=query, hits=(hit,), status="ok")


def test_resolver_resolves_pronoun_and_elliptical_follow_up() -> None:
    resolver = ConversationQueryResolver()

    pronoun = resolver.resolve(
        "How are they encrypted?",
        history=["How long are Acme production backups retained?"],
    )
    elliptical = resolver.resolve(
        "What about the overlap?",
        history=["What is the current Acme production token rotation interval?"],
    )
    standalone = resolver.resolve(
        "What is the current policy?",
        history=["Some unrelated history"],
    )

    assert pronoun.resolution == "pronoun_resolution"
    assert pronoun.resolved_query == "How are Acme production backups encrypted?"
    assert pronoun.history_used == (
        "How long are Acme production backups retained?",
    )
    assert elliptical.resolution == "elliptical_context"
    assert "Acme production token rotation interval" in elliptical.resolved_query
    assert standalone.resolution == "unchanged"
    assert standalone.resolved_query == standalone.original_query
    assert standalone.history_used == ()


def test_conversational_service_passes_resolved_query_to_retrieval() -> None:
    base = RecordingRetriever()
    service = ConversationalRetrievalService(
        MultiHopRetrievalService(base),
    )

    result = service.search_with_trace(
        context(),
        "How are they encrypted?",
        history=["How long are Acme production backups retained?"],
        top_k=3,
        at=NOW,
    )

    assert result.resolution == "pronoun_resolution"
    assert result.resolved_query == "How are Acme production backups encrypted?"
    assert result.retrieval.hits
    assert all(
        "Acme production backups" in query
        for query in base.queries
    )


def test_conversation_search_api_returns_resolution_trace() -> None:
    service = ConversationalRetrievalService(
        MultiHopRetrievalService(RecordingRetriever()),
    )
    app.dependency_overrides[get_conversational_retrieval_service] = lambda: service
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/retrieval/conversation/search",
            headers={
                "X-Atlas-Tenant-Id": "tenant-a",
                "X-Atlas-User-Id": "user-1",
                "X-Atlas-Groups": "all,ops",
            },
            json={
                "query": "How are they encrypted?",
                "history": [
                    "How long are Acme production backups retained?",
                ],
                "top_k": 3,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["resolution"] == "pronoun_resolution"
    assert payload["resolved_query"] == "How are Acme production backups encrypted?"
    assert payload["history_used"] == [
        "How long are Acme production backups retained?",
    ]
    assert payload["fused_evidence"]


def test_resolver_resolves_chinese_pronoun_and_elliptical_follow_up() -> None:
    resolver = ConversationQueryResolver()

    pronoun = resolver.resolve(
        "它的恢复演练周期是多久？",
        history=["Acme 生产环境备份保留多久？"],
    )
    elliptical = resolver.resolve(
        "那有效期呢？",
        history=["当前 Acme 生产环境 token 轮换周期是多少？"],
    )
    standalone = resolver.resolve(
        "支付 502 故障如何定级？",
        history=["Acme 生产环境备份保留多久？"],
    )

    assert pronoun.resolution == "pronoun_resolution"
    assert "Acme 生产环境备份" in pronoun.resolved_query
    assert "它" not in pronoun.resolved_query
    assert elliptical.resolution == "elliptical_context"
    assert "当前 Acme 生产环境 token" in elliptical.resolved_query
    assert standalone.resolution == "unchanged"
