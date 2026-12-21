from __future__ import annotations

from fastapi.testclient import TestClient

from atlasops.access import UserContext
from atlasops.api.dependencies import get_qa_service
from atlasops.generation import EvidencePassage, GenerationResult
from atlasops.main import app
from atlasops.qa import GroundedQAService
from atlasops.retrieval import RetrievalResult, RetrievedChunk

HIT = RetrievedChunk(
    chunk_id="rev:child",
    parent_chunk_id="rev:parent",
    logical_document_id="payment-runbook",
    revision_id="rev",
    score=0.92,
    text="Rollback the previous payment release.",
    parent_text=(
        "Payment Runbook\n\nRollback the previous payment release.\n\n"
        "Notify the incident commander."
    ),
    page_start=2,
    page_end=3,
    heading_path=("Runbook", "Rollback"),
)


class FakeRetrieval:
    def __init__(self, hits: tuple[RetrievedChunk, ...]) -> None:
        self.hits = hits
        self.calls = 0

    def search(
        self,
        _context: UserContext,
        query: str,
        *,
        top_k: int,
    ) -> RetrievalResult:
        self.calls += 1
        return RetrievalResult(
            query=query,
            hits=self.hits[:top_k],
            status="ok" if self.hits else "no_evidence",
        )


class FakeGenerator:
    def __init__(self, source_ids: tuple[str, ...]) -> None:
        self.source_ids = source_ids
        self.evidence: tuple[EvidencePassage, ...] = ()

    def generate(
        self,
        _question: str,
        evidence: tuple[EvidencePassage, ...],
    ) -> GenerationResult:
        self.evidence = evidence
        return GenerationResult(
            answer="Rollback the previous payment release.",
            source_ids=self.source_ids,
            model="fake-model",
        )


def context() -> UserContext:
    return UserContext(
        tenant_id="tenant-a",
        user_id="user-1",
        groups=frozenset({"all", "ops"}),
    )


def test_qa_returns_answer_and_structured_citation() -> None:
    retrieval = FakeRetrieval((HIT,))
    generator = FakeGenerator(("S1",))
    service = GroundedQAService(retrieval, generator)

    result = service.answer(context(), "How should payment be rolled back?")

    assert retrieval.calls == 1
    assert generator.evidence[0].source_id == "S1"
    assert result.status == "answered"
    assert result.answer == "Rollback the previous payment release."
    assert result.model == "fake-model"
    assert len(result.citations) == 1
    citation = result.citations[0]
    assert citation.source_id == "S1"
    assert citation.chunk_id == "rev:child"
    assert citation.revision_id == "rev"
    assert citation.page_start == 2


def test_qa_refuses_without_retrieval_evidence() -> None:
    retrieval = FakeRetrieval(())
    generator = FakeGenerator(("S1",))
    service = GroundedQAService(retrieval, generator)

    result = service.answer(context(), "What is the weather on Mars?")

    assert result.status == "insufficient_evidence"
    assert result.citations == ()
    assert result.model is None
    assert generator.evidence == ()


def test_qa_rejects_citation_ids_not_in_evidence() -> None:
    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        FakeGenerator(("S99",)),
    )

    result = service.answer(context(), "How should payment be rolled back?")

    assert result.status == "insufficient_evidence"
    assert result.citations == ()
    assert result.model is None


def test_qa_context_budget_truncates_parent_context() -> None:
    generator = FakeGenerator(("S1",))
    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        generator,
        max_context_chars=20,
    )

    service.answer(context(), "How should payment be rolled back?")

    assert len(generator.evidence) == 1
    assert len(generator.evidence[0].text) == 20


def test_qa_api_returns_answer_and_citations() -> None:
    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        FakeGenerator(("S1",)),
    )
    app.dependency_overrides[get_qa_service] = lambda: service
    client = TestClient(app)

    response = client.post(
        "/api/v1/qa/answer",
        headers={
            "X-Atlas-Tenant-Id": "tenant-a",
            "X-Atlas-User-Id": "user-1",
            "X-Atlas-Groups": "all,ops",
        },
        json={"question": "How should payment be rolled back?", "top_k": 3},
    )

    app.dependency_overrides.clear()
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "answered"
    assert payload["answer"] == "Rollback the previous payment release."
    assert payload["citations"][0]["source_id"] == "S1"
    assert payload["citations"][0]["revision_id"] == "rev"

