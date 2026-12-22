"""ACL-filtered Dense retrieval endpoint."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from atlasops.access import UserContext
from atlasops.api.auth import get_user_context
from atlasops.api.dependencies import (
    get_hybrid_rerank_service,
    get_hybrid_retrieval_service,
    get_retrieval_service,
    get_sparse_retrieval_service,
)
from atlasops.hybrid import HybridRetrievalService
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
