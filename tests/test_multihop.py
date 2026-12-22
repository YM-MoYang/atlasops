from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from atlasops.access import UserContext
from atlasops.api.dependencies import get_multihop_retrieval_service
from atlasops.embedding import FeatureHashEmbedder
from atlasops.evaluation_environment import prepare_evaluation_environment
from atlasops.main import app
from atlasops.multihop import (
    MultiHopRetrievalConfig,
    MultiHopRetrievalService,
    RuleBasedQueryPlanner,
)
from atlasops.retrieval import RetrievalCandidate, RetrievalResult
from atlasops.seed import load_seed_pack

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def candidate(
    chunk_id: str,
    revision_id: str,
    logical_id: str,
    text: str,
    score: float,
) -> RetrievalCandidate:
    return RetrievalCandidate(
        chunk_id=chunk_id,
        parent_chunk_id=f"{chunk_id}:parent",
        logical_document_id=logical_id,
        revision_id=revision_id,
        score=score,
        text=text,
        parent_text=f"Parent: {text}",
        page_start=1,
        page_end=1,
        heading_path=("Policy",),
        retriever="reranked",
    )


class QueryAwareRetriever:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.token = candidate(
            "token-child",
            "rev-token",
            "doc-token",
            "Production tokens rotate every 30 days.",
            0.9,
        )
        self.backup = candidate(
            "backup-child",
            "rev-backup",
            "doc-backup",
            "Production backups are retained for 35 days.",
            0.8,
        )

    def search(
        self,
        _context: UserContext,
        query: str,
        *,
        top_k: int,
        at: datetime,
    ) -> RetrievalResult:
        self.calls.append((query, top_k))
        folded = query.casefold()
        if "token" in folded and "backup" in folded:
            hits = (self.token, self.backup)
        elif "token" in folded:
            hits = (self.token,)
        elif "backup" in folded:
            hits = (self.backup,)
        else:
            hits = ()
        selected = hits[:top_k]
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


def test_rule_planner_decomposes_comparison_and_coordinated_questions() -> None:
    planner = RuleBasedQueryPlanner(max_routes=4)

    comparison = planner.plan(
        "Compare Acme production backup retention and token rotation intervals."
    )
    coordinated = planner.plan(
        "What cache latency threshold and production token age limit "
        "should both be monitored?"
    )
    single = planner.plan(
        "What is the current Acme production token rotation interval?"
    )

    assert [route.kind for route in comparison.routes] == [
        "original",
        "comparison_left",
        "comparison_right",
    ]
    assert "backup retention" in comparison.routes[1].query
    assert "token rotation" in comparison.routes[2].query
    assert [route.kind for route in coordinated.routes] == [
        "original",
        "aspect_left",
        "aspect_right",
    ]
    assert coordinated.routes[1].query == "cache latency threshold"
    assert coordinated.routes[2].query == "production token age limit"
    assert len(single.routes) == 1


def test_multihop_service_deduplicates_and_groups_route_evidence() -> None:
    base = QueryAwareRetriever()
    service = MultiHopRetrievalService(
        base,
        config=MultiHopRetrievalConfig(
            route_candidate_limit=3,
            max_per_logical_document=1,
        ),
    )

    result = service.search_with_trace(
        context(),
        "What are Acme's current production token interval and "
        "backup retention period?",
        top_k=5,
        at=NOW,
    )

    assert len(result.routes) == 3
    assert len(result.evidence_groups) == 3
    assert all(call[1] == 3 for call in base.calls)
    assert [hit.chunk_id for hit in result.hits] == [
        "token-child",
        "backup-child",
    ]
    assert len({hit.revision_id for hit in result.hits}) == 2
    assert len({hit.logical_document_id for hit in result.hits}) == 2
    assert all(hit.retriever == "multihop" for hit in result.hits)
    assert len(result.hits[0].component_scores) == 2
    assert {group.status for group in result.evidence_groups} == {"ok"}


def test_multihop_limits_duplicate_chunks_from_one_logical_document() -> None:
    first = candidate("a-1", "rev-a", "doc-a", "First token fact.", 0.95)
    second = candidate("a-2", "rev-a", "doc-a", "Second token fact.", 0.90)
    other = candidate("b-1", "rev-b", "doc-b", "Backup fact.", 0.80)

    class DuplicateRetriever:
        def search(
            self,
            _context: UserContext,
            query: str,
            *,
            top_k: int,
            at: datetime,
        ) -> RetrievalResult:
            hits = (first, second, other)[:top_k]
            return RetrievalResult(query=query, hits=hits, status="ok")

    service = MultiHopRetrievalService(
        DuplicateRetriever(),
        config=MultiHopRetrievalConfig(max_per_logical_document=1),
    )

    result = service.search(
        context(),
        "What token fact applies?",
        top_k=3,
        at=NOW,
    )

    assert [hit.chunk_id for hit in result.hits] == ["a-1", "b-1"]


def test_multihop_search_api_exposes_routes_and_evidence_groups() -> None:
    service = MultiHopRetrievalService(QueryAwareRetriever())
    app.dependency_overrides[get_multihop_retrieval_service] = lambda: service
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/retrieval/multihop/search",
            headers={
                "X-Atlas-Tenant-Id": "tenant-a",
                "X-Atlas-User-Id": "user-1",
                "X-Atlas-Groups": "all,ops",
            },
            json={
                "query": (
                    "What are the production token interval and "
                    "backup retention period?"
                ),
                "top_k": 5,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert len(payload["routes"]) == 3
    assert len(payload["evidence_groups"]) == 3
    assert len(payload["fused_evidence"]) == 2
    assert payload["rejected_stale_revision_ids"] == []
    assert all(hit["retriever"] == "multihop" for hit in payload["hits"])
    assert all(
        group["route"]["kind"].startswith(("original", "aspect"))
        for group in payload["evidence_groups"]
    )


def test_conflict_fusion_rejects_non_current_revision() -> None:
    stale = candidate(
        "stale-child",
        "rev-stale",
        "doc-token",
        "Old policy rotates tokens every 90 days.",
        0.99,
    )
    current = candidate(
        "current-child",
        "rev-current",
        "doc-token",
        "Current policy rotates tokens every 30 days.",
        0.80,
    )

    class ConflictRetriever:
        def search(
            self,
            _context: UserContext,
            query: str,
            *,
            top_k: int,
            at: datetime,
        ) -> RetrievalResult:
            return RetrievalResult(
                query=query,
                hits=(stale, current)[:top_k],
                status="ok",
            )

    class ScalarRows:
        def all(self) -> list[str]:
            return ["rev-current"]

    class CurrentRevisionSession:
        def scalars(self, _statement: object) -> ScalarRows:
            return ScalarRows()

    service = MultiHopRetrievalService(
        ConflictRetriever(),
        session=CurrentRevisionSession(),
    )

    result = service.search_with_trace(
        context(),
        "What token policy is current?",
        top_k=3,
        at=NOW,
    )

    assert [hit.revision_id for hit in result.hits] == ["rev-current"]
    assert result.rejected_stale_revision_ids == ("rev-stale",)
    assert result.fused_evidence[0].revision_id == "rev-current"
    assert result.fused_evidence[0].supporting_routes


def test_comparison_question_retrieves_multiple_documents_from_seed() -> None:
    seed = load_seed_pack(PROJECT_ROOT / "data" / "seed")
    question = next(
        item for item in seed.questions if item.question_id == "q057"
    )
    environment = prepare_evaluation_environment(
        seed,
        embedder=FeatureHashEmbedder(dimension=128),
        collection_name="atlasops_multihop_test",
        min_score=0.25,
        sparse_min_score=3.0,
        rerank_min_score=0.05,
    )
    try:
        service = environment.retrievers["multihop"]
        result = service.search_with_trace(
            seed.user_by_id(question.user_id).to_context(),
            question.question,
            top_k=5,
            at=NOW,
        )
    finally:
        environment.session.close()
        environment.client.close()

    retrieved_ids = {hit.revision_id for hit in result.hits}
    assert set(question.expected_evidence).issubset(retrieved_ids)
    assert len({hit.logical_document_id for hit in result.hits}) >= 2
    assert len(result.evidence_groups) == len(result.routes)


def test_invalid_multihop_configuration_and_query_are_rejected() -> None:
    with pytest.raises(ValueError, match="rrf_k"):
        MultiHopRetrievalConfig(rrf_k=0)
    with pytest.raises(ValueError, match="max_routes"):
        RuleBasedQueryPlanner(max_routes=0)
    with pytest.raises(ValueError, match="blank"):
        RuleBasedQueryPlanner().plan("   ")
