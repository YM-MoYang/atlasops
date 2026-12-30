from __future__ import annotations

import json

from fastapi.testclient import TestClient

from atlasops.access import UserContext
from atlasops.api.dependencies import get_qa_service
from atlasops.generation import (
    EvidencePassage,
    GenerationCitation,
    GenerationResult,
)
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
VALID_CITATIONS = (
    GenerationCitation(
        source_id="S1",
        quote="Rollback the previous payment release.",
    ),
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
    def __init__(
        self,
        citations: tuple[GenerationCitation, ...],
        answer: str = "Rollback the previous payment release.",
    ) -> None:
        self.citations = citations
        self.answer = answer
        self.evidence: tuple[EvidencePassage, ...] = ()

    def generate(
        self,
        _question: str,
        evidence: tuple[EvidencePassage, ...],
    ) -> GenerationResult:
        self.evidence = evidence
        return GenerationResult(
            answer=self.answer,
            citations=self.citations,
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
    generator = FakeGenerator(VALID_CITATIONS)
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
    assert citation.page_end == 3
    assert citation.quote == "Rollback the previous payment release."
    assert citation.evidence_field == "parent"
    assert citation.evidence_start > 0
    assert result.validation_errors == ()
    assert len(result.evidence) == 1
    assert result.evidence[0].source_id == "S1"
    assert result.evidence[0].cited is True
    assert result.evidence[0].text == HIT.parent_text
    assert [span.stage for span in result.trace] == [
        "retrieval",
        "evidence_pack",
        "generation",
        "citation_validation",
        "total",
    ]
    assert all(span.duration_ms >= 0 for span in result.trace)


def test_qa_refuses_without_retrieval_evidence() -> None:
    retrieval = FakeRetrieval(())
    generator = FakeGenerator(VALID_CITATIONS)
    service = GroundedQAService(retrieval, generator)

    result = service.answer(context(), "What is the weather on Mars?")

    assert result.status == "insufficient_evidence"
    assert result.citations == ()
    assert result.model is None
    assert generator.evidence == ()
    assert result.validation_errors == ("no_retrieval_evidence",)
    assert [span.stage for span in result.trace] == ["retrieval", "total"]


def test_qa_rejects_citation_ids_not_in_evidence() -> None:
    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        FakeGenerator(
            (
                GenerationCitation(
                    source_id="S99",
                    quote="Rollback the previous payment release.",
                ),
            )
        ),
    )

    result = service.answer(context(), "How should payment be rolled back?")

    assert result.status == "citation_validation_failed"
    assert result.citations == ()
    assert result.model is None
    assert "unknown_source_id:S99" in result.validation_errors
    assert "answer_not_supported_by_quotes" in result.validation_errors


def test_qa_context_budget_truncates_parent_context() -> None:
    generator = FakeGenerator(
        (
            GenerationCitation(
                source_id="S1",
                quote="Rollback the previous",
            ),
        )
    )
    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        generator,
        max_context_chars=20,
    )

    service.answer(context(), "How should payment be rolled back?")

    assert len(generator.evidence) == 1
    assert len(generator.evidence[0].text) == 20
    result = service.answer(context(), "How should payment be rolled back?")
    assert result.status == "citation_validation_failed"


def test_qa_api_returns_answer_and_citations() -> None:
    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        FakeGenerator(VALID_CITATIONS),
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
    assert payload["citations"][0]["quote"] == (
        "Rollback the previous payment release."
    )
    assert payload["citations"][0]["evidence_end"] > payload["citations"][0][
        "evidence_start"
    ]
    assert payload["evidence"][0]["source_id"] == "S1"
    assert payload["evidence"][0]["cited"] is True
    assert payload["evidence"][0]["revision_id"] == "rev"
    assert [span["stage"] for span in payload["trace"]] == [
        "retrieval",
        "evidence_pack",
        "generation",
        "citation_validation",
        "total",
    ]
    assert payload["validation_errors"] == []


def _sse_events(body: str) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    for block in body.strip().split("\n\n"):
        lines = block.splitlines()
        event = next(line[7:] for line in lines if line.startswith("event: "))
        data = next(line[6:] for line in lines if line.startswith("data: "))
        events.append((event, json.loads(data)))
    return events


def test_qa_sse_stream_emits_trace_tokens_and_final_answer() -> None:
    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        FakeGenerator(VALID_CITATIONS),
    )
    app.dependency_overrides[get_qa_service] = lambda: service
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/qa/stream",
            headers={
                "X-Atlas-Tenant-Id": "tenant-a",
                "X-Atlas-User-Id": "user-1",
                "X-Atlas-Groups": "all,ops",
            },
            json={
                "question": "How should payment be rolled back?",
                "top_k": 3,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _sse_events(response.text)
    names = [name for name, _ in events]
    traces = [data for name, data in events if name == "trace"]
    tokens = "".join(
        str(data["text"])
        for name, data in events
        if name == "token"
    )
    answer = next(data for name, data in events if name == "answer")
    done = next(data for name, data in events if name == "done")

    assert [span["stage"] for span in traces] == [
        "retrieval",
        "evidence_pack",
        "generation",
        "citation_validation",
    ]
    assert names[-2:] == ["answer", "done"]
    assert tokens == "Rollback the previous payment release."
    assert answer["status"] == "answered"
    assert answer["evidence"][0]["source_id"] == "S1"
    assert answer["trace"][-1]["stage"] == "total"
    assert done["status"] == "complete"
    assert float(done["duration_ms"]) >= 0


def test_qa_sse_rejects_blank_question_before_streaming() -> None:
    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        FakeGenerator(VALID_CITATIONS),
    )
    app.dependency_overrides[get_qa_service] = lambda: service
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/qa/stream",
            headers={
                "X-Atlas-Tenant-Id": "tenant-a",
                "X-Atlas-User-Id": "user-1",
                "X-Atlas-Groups": "all,ops",
            },
            json={"question": "   ", "top_k": 3},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422


def test_qa_stream_supports_conversational_multihop_history() -> None:
    from atlasops.conversation import ConversationalRetrievalService
    from atlasops.multihop import MultiHopRetrievalService

    class BaseRetrieval:
        def __init__(self) -> None:
            self.queries: list[str] = []

        def search(
            self,
            _context: UserContext,
            query: str,
            *,
            top_k: int = 5,
            at=None,
        ) -> RetrievalResult:
            self.queries.append(query)
            return RetrievalResult(query=query, hits=(HIT,)[:top_k], status="ok")

    base = BaseRetrieval()
    conversational = ConversationalRetrievalService(MultiHopRetrievalService(base))
    service = GroundedQAService(conversational, FakeGenerator(VALID_CITATIONS))
    app.dependency_overrides[get_qa_service] = lambda: service
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/qa/stream",
            headers={
                "X-Atlas-Tenant-Id": "tenant-a",
                "X-Atlas-User-Id": "user-1",
                "X-Atlas-Groups": "all,ops",
            },
            json={
                "question": "How should it be rolled back?",
                "history": ["What triggers the Payment API 502 playbook?"],
                "top_k": 3,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    events = _sse_events(response.text)
    answer = next(data for name, data in events if name == "answer")
    assert answer["status"] == "answered"
    assert answer["resolution"] == "pronoun_resolution"
    assert "Payment API 502 playbook" in answer["resolved_query"]
    assert answer["routes"]
    assert any("Payment API 502 playbook" in query for query in base.queries)


def test_qa_sse_emits_live_tokens_before_generation_trace_and_reports_usage() -> None:
    from atlasops.generation import GenerationStreamEvent, TokenUsage

    class NativeStreamingGenerator:
        def generate(self, _question: str, _evidence: tuple[EvidencePassage, ...]):
            raise AssertionError("stream_generate should be preferred")

        def stream_generate(
            self,
            _question: str,
            _evidence: tuple[EvidencePassage, ...],
        ):
            yield GenerationStreamEvent(event="token", text="Rollback ")
            yield GenerationStreamEvent(event="token", text="the release [S1].")
            yield GenerationStreamEvent(
                event="result",
                result=GenerationResult(
                    answer="Rollback the release [S1].",
                    citations=VALID_CITATIONS,
                    model="deepseek-chat",
                    usage=TokenUsage(
                        prompt_tokens=100,
                        completion_tokens=15,
                        total_tokens=115,
                    ),
                    ttft_ms=12.5,
                ),
            )

    service = GroundedQAService(
        FakeRetrieval((HIT,)),
        NativeStreamingGenerator(),
    )
    app.dependency_overrides[get_qa_service] = lambda: service
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/qa/stream",
            headers={
                "X-Atlas-Tenant-Id": "tenant-a",
                "X-Atlas-User-Id": "user-1",
                "X-Atlas-Groups": "all,ops",
            },
            json={"question": "How should payment be rolled back?", "top_k": 3},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    events = _sse_events(response.text)
    first_token_idx = next(i for i, (name, _) in enumerate(events) if name == "token")
    gen_trace_idx = next(
        i
        for i, (name, data) in enumerate(events)
        if name == "trace" and data["stage"] == "generation"
    )
    assert first_token_idx < gen_trace_idx
    tokens = "".join(str(data["text"]) for name, data in events if name == "token")
    assert tokens == "Rollback the release [S1]."
    answer = next(data for name, data in events if name == "answer")
    assert answer["status"] == "answered"
    assert answer["ttft_ms"] == 12.5
    assert answer["usage"]["total_tokens"] == 115

