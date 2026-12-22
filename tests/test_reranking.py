from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from atlasops.access import UserContext
from atlasops.api.dependencies import get_hybrid_rerank_service
from atlasops.main import app
from atlasops.reranking import (
    LexicalCrossEncoderReranker,
    RerankRetrievalConfig,
    RerankRetrievalService,
    SentenceTransformersCrossEncoderReranker,
)
from atlasops.retrieval import RetrievalCandidate, RetrievalResult

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def candidate(
    chunk_id: str,
    logical_id: str,
    text: str,
    score: float,
) -> RetrievalCandidate:
    return RetrievalCandidate(
        chunk_id=chunk_id,
        parent_chunk_id=f"{chunk_id}:parent",
        logical_document_id=logical_id,
        revision_id=f"rev-{logical_id}",
        score=score,
        text=text,
        parent_text=f"Parent: {text}",
        page_start=1,
        page_end=1,
        heading_path=("Runbook",),
        retriever="hybrid",
    )


class FakeBaseRetriever:
    def __init__(self, hits: tuple[RetrievalCandidate, ...]) -> None:
        self.hits = hits
        self.requested_limits: list[int] = []

    def search(
        self,
        _context: UserContext,
        query: str,
        *,
        top_k: int,
        at: datetime,
    ) -> RetrievalResult:
        self.requested_limits.append(top_k)
        selected = self.hits[:top_k]
        return RetrievalResult(
            query=query,
            hits=selected,
            status="ok" if selected else "no_evidence",
        )


def context() -> UserContext:
    return UserContext(
        tenant_id="tenant-a",
        user_id="user-1",
        groups=frozenset({"all", "ops"}),
    )


def test_lexical_cross_encoder_fallback_ranks_query_interaction() -> None:
    reranker = LexicalCrossEncoderReranker()

    exact, weak, unrelated = reranker.score(
        "rollback payment API 502",
        [
            "Rollback payment API 502 immediately.",
            "Payment API metrics dashboard.",
            "Domestic payment fee policy.",
        ],
    )

    assert exact > weak > unrelated
    assert exact == 1.0
    assert unrelated >= 0.0


def test_reranker_reorders_candidates_with_budget_and_diversity() -> None:
    base = FakeBaseRetriever(
        (
            candidate("c1", "ticket", "Open a support ticket.", 0.95),
            candidate("c2", "payment", "Rollback payment API 502 now.", 0.50),
            candidate("c3", "payment", "Inspect payment dashboards.", 0.45),
            candidate("c4", "billing", "Payment fee policy.", 0.80),
        )
    )
    service = RerankRetrievalService(
        base,
        LexicalCrossEncoderReranker(),
        config=RerankRetrievalConfig(
            candidate_limit=4,
            minimum_score=0.05,
            max_per_logical_document=1,
        ),
    )

    result = service.search(
        context(),
        "rollback payment API 502",
        top_k=2,
        at=NOW,
    )

    assert base.requested_limits == [4]
    assert [hit.chunk_id for hit in result.hits] == ["c2", "c4"]
    assert all(hit.retriever == "reranked" for hit in result.hits)
    assert all(hit.rerank_score is not None for hit in result.hits)
    assert result.hits[0].original_score == 0.50
    assert result.hits[0].rerank_score > result.hits[1].rerank_score


def test_rerank_threshold_can_produce_no_evidence() -> None:
    base = FakeBaseRetriever(
        (
            candidate("c1", "ticket", "Open a support ticket.", 0.9),
            candidate("c2", "payment", "Rollback payment API 502 now.", 0.5),
        )
    )
    service = RerankRetrievalService(
        base,
        LexicalCrossEncoderReranker(),
        config=RerankRetrievalConfig(
            candidate_limit=2,
            minimum_score=0.9,
        ),
    )

    result = service.search(
        context(),
        "rollback payment API 502",
        top_k=2,
        at=NOW,
    )

    assert result.status == "ok"
    assert [hit.chunk_id for hit in result.hits] == ["c2"]


def test_sentence_transformers_adapter_accepts_injected_model() -> None:
    class FakeCrossEncoder:
        def predict(self, pairs: list[tuple[str, str]], *, batch_size: int) -> list[float]:
            assert batch_size == 2
            return [float(len(document)) for _, document in pairs]

    reranker = SentenceTransformersCrossEncoderReranker(
        "fake-model",
        batch_size=2,
        model=FakeCrossEncoder(),
    )

    scores = reranker.score("query", ("short", "a much longer passage"))

    assert scores == [5.0, 21.0]


def test_hybrid_rerank_api() -> None:
    base = FakeBaseRetriever(
        (candidate("c2", "payment", "Rollback payment API 502 now.", 0.5),)
    )
    service = RerankRetrievalService(base, LexicalCrossEncoderReranker())
    app.dependency_overrides[get_hybrid_rerank_service] = lambda: service
    client = TestClient(app)

    response = client.post(
        "/api/v1/retrieval/hybrid-rerank/search",
        headers={
            "X-Atlas-Tenant-Id": "tenant-a",
            "X-Atlas-User-Id": "user-1",
            "X-Atlas-Groups": "all,ops",
        },
        json={"query": "rollback payment API 502", "top_k": 3},
    )

    app.dependency_overrides.clear()
    assert response.status_code == 200
    hit = response.json()["hits"][0]
    assert hit["retriever"] == "reranked"
    assert hit["rerank_score"] is not None
    assert hit["original_score"] == 0.5

