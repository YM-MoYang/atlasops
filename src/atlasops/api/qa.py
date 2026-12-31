"""Grounded question-answering endpoint."""

from __future__ import annotations

import json
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from atlasops.access import UserContext
from atlasops.api.auth import get_user_context
from atlasops.api.dependencies import get_qa_service
from atlasops.citations import ValidatedCitation
from atlasops.metrics import METRICS
from atlasops.qa import (
    AnswerEvidence,
    AnswerResult,
    GroundedQAService,
    TraceSpan,
)
from atlasops.rate_limit import enforce_rate_limit

router = APIRouter(prefix="/api/v1/qa", tags=["qa"])


class QuestionRequest(BaseModel):
    question: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)
    history: list[str] = Field(default_factory=list, max_length=10)


class CitationResponse(BaseModel):
    source_id: str
    chunk_id: str
    parent_chunk_id: str | None
    logical_document_id: str
    revision_id: str
    page_start: int | None
    page_end: int | None
    heading_path: list[str]
    quote: str
    evidence_field: str
    evidence_start: int
    evidence_end: int


class EvidenceResponse(BaseModel):
    source_id: str
    chunk_id: str
    parent_chunk_id: str | None
    logical_document_id: str
    revision_id: str
    score: float
    text: str
    page_start: int | None
    page_end: int | None
    heading_path: list[str]
    cited: bool


class TraceSpanResponse(BaseModel):
    stage: str
    status: str
    duration_ms: float
    details: dict[str, object]


class TokenUsageResponse(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class AnswerResponse(BaseModel):
    question: str
    answer: str
    status: str
    citations: list[CitationResponse]
    evidence: list[EvidenceResponse]
    trace: list[TraceSpanResponse]
    model: str | None
    validation_errors: list[str]
    resolved_query: str | None = None
    resolution: str = "unchanged"
    routes: list[str] = Field(default_factory=list)
    usage: TokenUsageResponse = Field(default_factory=TokenUsageResponse)
    ttft_ms: float | None = None


def _citation_response(citation: ValidatedCitation) -> CitationResponse:
    return CitationResponse(
        source_id=citation.source_id,
        chunk_id=citation.chunk_id,
        parent_chunk_id=citation.parent_chunk_id,
        logical_document_id=citation.logical_document_id,
        revision_id=citation.revision_id,
        page_start=citation.page_start,
        page_end=citation.page_end,
        heading_path=list(citation.heading_path),
        quote=citation.quote,
        evidence_field=citation.evidence_field,
        evidence_start=citation.evidence_start,
        evidence_end=citation.evidence_end,
    )


def _evidence_response(evidence: AnswerEvidence) -> EvidenceResponse:
    return EvidenceResponse(
        source_id=evidence.source_id,
        chunk_id=evidence.chunk_id,
        parent_chunk_id=evidence.parent_chunk_id,
        logical_document_id=evidence.logical_document_id,
        revision_id=evidence.revision_id,
        score=evidence.score,
        text=evidence.text,
        page_start=evidence.page_start,
        page_end=evidence.page_end,
        heading_path=list(evidence.heading_path),
        cited=evidence.cited,
    )


def _trace_response(span: TraceSpan) -> TraceSpanResponse:
    return TraceSpanResponse(
        stage=span.stage,
        status=span.status,
        duration_ms=span.duration_ms,
        details=span.details,
    )


def _answer_response(result: AnswerResult) -> AnswerResponse:
    return AnswerResponse(
        question=result.question,
        answer=result.answer,
        status=result.status,
        citations=[
            _citation_response(citation)
            for citation in result.citations
        ],
        evidence=[
            _evidence_response(evidence)
            for evidence in result.evidence
        ],
        trace=[_trace_response(span) for span in result.trace],
        model=result.model,
        validation_errors=list(result.validation_errors),
        resolved_query=result.resolved_query,
        resolution=result.resolution,
        routes=list(result.routes),
        usage=TokenUsageResponse(
            prompt_tokens=result.usage.prompt_tokens,
            completion_tokens=result.usage.completion_tokens,
            total_tokens=result.usage.total_tokens,
        ),
        ttft_ms=result.ttft_ms,
    )


@router.post("/answer", response_model=AnswerResponse)
def answer_question(
    request: QuestionRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[GroundedQAService, Depends(get_qa_service)],
) -> AnswerResponse:
    enforce_rate_limit(context, scope="qa")
    started = time.perf_counter()
    try:
        result = service.answer(
            context,
            request.question,
            history=request.history,
            top_k=request.top_k,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    METRICS.inc("atlasops_qa_requests_total", status=result.status, mode="sync")
    METRICS.observe("atlasops_qa_latency_ms", (time.perf_counter() - started) * 1000)
    return _answer_response(result)


def _sse(event: str, payload: object) -> str:
    data = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return f"event: {event}\ndata: {data}\n\n"


def _answer_chunks(text: str, chunk_size: int = 32) -> list[str]:
    return [
        text[index : index + chunk_size]
        for index in range(0, len(text), chunk_size)
    ]


def _stream_events(
    service: GroundedQAService,
    context: UserContext,
    question: str,
    history: list[str],
    top_k: int,
):
    started = time.perf_counter()
    streamed_live_tokens = False
    try:
        for event in service.stream_answer(
            context,
            question,
            history=history,
            top_k=top_k,
        ):
            if event.event == "trace" and event.span is not None:
                yield _sse("trace", _trace_response(event.span).model_dump())
                continue
            if event.event == "token" and event.text:
                streamed_live_tokens = True
                yield _sse("token", {"text": event.text})
                continue
            if event.answer is None:
                continue
            if not streamed_live_tokens:
                for chunk in _answer_chunks(event.answer.answer):
                    yield _sse("token", {"text": chunk})
            yield _sse(
                "answer",
                _answer_response(event.answer).model_dump(mode="json"),
            )
            elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
            METRICS.inc(
                "atlasops_qa_requests_total",
                status=event.answer.status,
                mode="stream",
            )
            METRICS.observe("atlasops_qa_latency_ms", elapsed_ms)
            yield _sse(
                "done",
                {
                    "status": "complete",
                    "duration_ms": elapsed_ms,
                },
            )
    except Exception as error:
        METRICS.inc("atlasops_qa_requests_total", status="error", mode="stream")
        yield _sse(
            "error",
            {
                "detail": str(error)[:500],
                "error_type": type(error).__name__,
            },
        )
        yield _sse(
            "done",
            {
                "status": "failed",
                "duration_ms": round(
                    (time.perf_counter() - started) * 1000,
                    3,
                ),
            },
        )


@router.post("/stream")
def stream_question(
    request: QuestionRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[GroundedQAService, Depends(get_qa_service)],
) -> StreamingResponse:
    enforce_rate_limit(context, scope="qa")
    if not request.question.strip():
        raise HTTPException(status_code=422, detail="question must not be blank")
    return StreamingResponse(
        _stream_events(
            service,
            context,
            request.question,
            request.history,
            request.top_k,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
