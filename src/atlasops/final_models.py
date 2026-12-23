"""Data contracts for the final 150-question evaluation."""

from __future__ import annotations

from dataclasses import dataclass

from atlasops.seed import EvalQuestion


@dataclass(frozen=True)
class FinalQuestion:
    suite: str
    question: EvalQuestion


@dataclass(frozen=True)
class FinalQuestionResult:
    question_id: str
    suite: str
    category: str
    answerable: bool
    expected_revision_ids: tuple[str, ...]
    retrieved_revision_ids: tuple[str, ...]
    resolved_query: str
    resolution: str
    recall_at_k: float
    ndcg_at_k: float
    reciprocal_rank: float
    full_evidence_coverage: bool
    answer_status: str
    route_count: int
    stale_leak_count: int
    forbidden_leak_count: int
    latency_ms: float


@dataclass(frozen=True)
class FinalMetrics:
    questions: int
    answerable_questions: int
    unanswerable_questions: int
    retrieval_recall_at_k: float
    retrieval_ndcg_at_k: float
    retrieval_mrr: float
    full_evidence_coverage_rate: float
    multi_document_rate: float
    answerable_answer_rate: float
    no_answer_refusal_rate: float
    permission_refusal_rate: float
    forbidden_leak_count: int
    stale_leak_count: int
    p50_latency_ms: float
    p95_latency_ms: float


@dataclass(frozen=True)
class CostSummary:
    external_api_calls: int
    external_api_cost_usd: float
    local_retrieval_calls: int
    routes_per_query: float
    gpu_compute_seconds_total: float
    gpu_compute_seconds_per_query: float
    gpu_hourly_rate_usd: float
    estimated_gpu_cost_usd: float
    estimated_cost_per_1000_queries_usd: float


@dataclass(frozen=True)
class MetricSlice:
    scope: str
    key: str
    questions: int
    recall_at_k: float
    ndcg_at_k: float
    mrr: float
    full_evidence_coverage_rate: float
    refusal_or_answer_rate: float


@dataclass(frozen=True)
class ErrorCase:
    question_id: str
    suite: str
    category: str
    reason: str
    recall_at_k: float
    expected_revision_ids: tuple[str, ...]
    retrieved_revision_ids: tuple[str, ...]


@dataclass(frozen=True)
class FinalEvaluationReport:
    retriever_mode: str
    top_k: int
    embedding: str
    metrics: FinalMetrics
    cost: CostSummary
    slices: tuple[MetricSlice, ...]
    error_summary: dict[str, int]
    errors: tuple[ErrorCase, ...]
    results: tuple[FinalQuestionResult, ...]
