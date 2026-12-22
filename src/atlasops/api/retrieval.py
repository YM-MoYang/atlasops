"""ACL-filtered Dense retrieval endpoint."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from atlasops.access import UserContext
from atlasops.api.auth import get_user_context
from atlasops.api.dependencies import (
    get_conversational_retrieval_service,
    get_hybrid_rerank_service,
    get_hybrid_retrieval_service,
    get_multihop_retrieval_service,
    get_retrieval_service,
    get_sparse_retrieval_service,
)
from atlasops.conversation import (
    ConversationalRetrievalResult,
    ConversationalRetrievalService,
)
from atlasops.hybrid import HybridRetrievalService
from atlasops.multihop import (
    EvidenceGroup,
    FusedEvidence,
    MultiHopRetrievalResult,
    MultiHopRetrievalService,
    QueryRoute,
)
from atlasops.reranking import RerankRetrievalService
from atlasops.retrieval import (
    DenseRetrievalService,
    RetrievalCandidate,
    RetrieverContribution,
)
from atlasops.sparse import SparseRetrievalService

router = APIRouter(prefix="/api/v1/retrieval", tags=["retrieval"])


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)


class RetrievedChunkResponse(BaseModel):
    chunk_id: str
    parent_chunk_id: str | None
    logical_document_id: str
    revision_id: str
    score: float
    text: str
    parent_text: str | None
    page_start: int | None
    page_end: int | None
    heading_path: list[str]
    retriever: str
    component_scores: list[RetrieverContributionResponse]
    original_score: float | None
    rerank_score: float | None


class RetrieverContributionResponse(BaseModel):
    retriever: str
    rank: int
    raw_score: float


class SearchResponse(BaseModel):
    query: str
    status: str
    hits: list[RetrievedChunkResponse]


class QueryRouteResponse(BaseModel):
    query: str
    kind: str
    weight: float


class EvidenceGroupResponse(BaseModel):
    route: QueryRouteResponse
    status: str
    hits: list[RetrievedChunkResponse]


class FusedEvidenceResponse(BaseModel):
    logical_document_id: str
    revision_id: str
    chunk_id: str
    supporting_routes: list[str]
    score: float


class MultiHopSearchResponse(SearchResponse):
    routes: list[QueryRouteResponse]
    evidence_groups: list[EvidenceGroupResponse]
    fused_evidence: list[FusedEvidenceResponse]
    rejected_stale_revision_ids: list[str]


class ConversationSearchRequest(SearchRequest):
    history: list[str] = Field(default_factory=list, max_length=10)


class ConversationalSearchResponse(MultiHopSearchResponse):
    original_query: str
    resolved_query: str
    resolution: str
    history_used: list[str]


def _response(chunk: RetrievalCandidate) -> RetrievedChunkResponse:
    return RetrievedChunkResponse(
        chunk_id=chunk.chunk_id,
        parent_chunk_id=chunk.parent_chunk_id,
        logical_document_id=chunk.logical_document_id,
        revision_id=chunk.revision_id,
        score=chunk.score,
        text=chunk.text,
        parent_text=chunk.parent_text,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        heading_path=list(chunk.heading_path),
        retriever=chunk.retriever,
        component_scores=[
            _contribution_response(contribution) for contribution in chunk.component_scores
        ],
        original_score=chunk.original_score,
        rerank_score=chunk.rerank_score,
    )


def _contribution_response(
    contribution: RetrieverContribution,
) -> RetrieverContributionResponse:
    return RetrieverContributionResponse(
        retriever=contribution.retriever,
        rank=contribution.rank,
        raw_score=contribution.raw_score,
    )


def _route_response(route: QueryRoute) -> QueryRouteResponse:
    return QueryRouteResponse(
        query=route.query,
        kind=route.kind,
        weight=route.weight,
    )


def _evidence_group_response(group: EvidenceGroup) -> EvidenceGroupResponse:
    return EvidenceGroupResponse(
        route=_route_response(group.route),
        status=group.status,
        hits=[_response(hit) for hit in group.hits],
    )


def _fused_evidence_response(evidence: FusedEvidence) -> FusedEvidenceResponse:
    return FusedEvidenceResponse(
        logical_document_id=evidence.logical_document_id,
        revision_id=evidence.revision_id,
        chunk_id=evidence.chunk_id,
        supporting_routes=list(evidence.supporting_routes),
        score=evidence.score,
    )


@router.post("/search", response_model=SearchResponse)
def search(
    request: SearchRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[DenseRetrievalService, Depends(get_retrieval_service)],
) -> SearchResponse:
    try:
        result = service.search(
            context,
            request.query,
            top_k=request.top_k,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return SearchResponse(
        query=result.query,
        status=result.status,
        hits=[_response(chunk) for chunk in result.hits],
    )


@router.post("/sparse/search", response_model=SearchResponse)
def sparse_search(
    request: SearchRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[
        SparseRetrievalService,
        Depends(get_sparse_retrieval_service),
    ],
) -> SearchResponse:
    try:
        result = service.search(
            context,
            request.query,
            top_k=request.top_k,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return SearchResponse(
        query=result.query,
        status=result.status,
        hits=[_response(chunk) for chunk in result.hits],
    )


@router.post("/hybrid/search", response_model=SearchResponse)
def hybrid_search(
    request: SearchRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[
        HybridRetrievalService,
        Depends(get_hybrid_retrieval_service),
    ],
) -> SearchResponse:
    try:
        result = service.search(
            context,
            request.query,
            top_k=request.top_k,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return SearchResponse(
        query=result.query,
        status=result.status,
        hits=[_response(chunk) for chunk in result.hits],
    )


@router.post("/hybrid-rerank/search", response_model=SearchResponse)
def hybrid_rerank_search(
    request: SearchRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[
        RerankRetrievalService,
        Depends(get_hybrid_rerank_service),
    ],
) -> SearchResponse:
    try:
        result = service.search(
            context,
            request.query,
            top_k=request.top_k,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return SearchResponse(
        query=result.query,
        status=result.status,
        hits=[_response(chunk) for chunk in result.hits],
    )


@router.post("/multihop/search", response_model=MultiHopSearchResponse)
def multihop_search(
    request: SearchRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[
        MultiHopRetrievalService,
        Depends(get_multihop_retrieval_service),
    ],
) -> MultiHopSearchResponse:
    try:
        result: MultiHopRetrievalResult = service.search_with_trace(
            context,
            request.query,
            top_k=request.top_k,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return MultiHopSearchResponse(
        query=result.query,
        status=result.status,
        hits=[_response(chunk) for chunk in result.hits],
        routes=[_route_response(route) for route in result.routes],
        evidence_groups=[
            _evidence_group_response(group)
            for group in result.evidence_groups
        ],
        fused_evidence=[
            _fused_evidence_response(evidence)
            for evidence in result.fused_evidence
        ],
        rejected_stale_revision_ids=list(
            result.rejected_stale_revision_ids
        ),
    )


@router.post(
    "/conversation/search",
    response_model=ConversationalSearchResponse,
)
def conversation_search(
    request: ConversationSearchRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    service: Annotated[
        ConversationalRetrievalService,
        Depends(get_conversational_retrieval_service),
    ],
) -> ConversationalSearchResponse:
    try:
        result: ConversationalRetrievalResult = service.search_with_trace(
            context,
            request.query,
            history=request.history,
            top_k=request.top_k,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    retrieval = result.retrieval
    return ConversationalSearchResponse(
        query=result.original_query,
        original_query=result.original_query,
        resolved_query=result.resolved_query,
        resolution=result.resolution,
        history_used=list(result.history_used),
        status=retrieval.status,
        hits=[_response(chunk) for chunk in retrieval.hits],
        routes=[_route_response(route) for route in retrieval.routes],
        evidence_groups=[
            _evidence_group_response(group)
            for group in retrieval.evidence_groups
        ],
        fused_evidence=[
            _fused_evidence_response(evidence)
            for evidence in retrieval.fused_evidence
        ],
        rejected_stale_revision_ids=list(
            retrieval.rejected_stale_revision_ids
        ),
    )
