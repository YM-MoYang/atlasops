"""Grounded question-answering endpoint."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from atlasops.access import UserContext
from atlasops.api.auth import get_user_context
from atlasops.api.dependencies import get_qa_service
from atlasops.citations import ValidatedCitation
from atlasops.qa import AnswerEvidence, GroundedQAService

router = APIRouter(prefix="/api/v1/qa", tags=["qa"])


class QuestionRequest(BaseModel):
    question: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)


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


class AnswerResponse(BaseModel):
    question: str
    answer: str
    status: str
    citations: list[CitationResponse]
    evidence: list[EvidenceResponse]
    model: str | None
    validation_errors: list[str]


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


@router.post("/answer", response_model=AnswerResponse)
def answer_question(
    request: QuestionRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[GroundedQAService, Depends(get_qa_service)],
) -> AnswerResponse:
    try:
        result = service.answer(
            context,
            request.question,
            top_k=request.top_k,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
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
        model=result.model,
        validation_errors=list(result.validation_errors),
    )

