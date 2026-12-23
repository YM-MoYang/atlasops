"""Unified 150-question final evaluation with cost and error analysis."""

from __future__ import annotations

import time
from pathlib import Path

from atlasops.conversation import ConversationalRetrievalService
from atlasops.embedding import (
    EmbeddingProvider,
    FeatureHashEmbedder,
    SentenceTransformerEmbeddingProvider,
)
from atlasops.evaluation import (
    ndcg_at_k,
    percentile,
    recall_at_k,
    reciprocal_rank,
)
from atlasops.evaluation_environment import prepare_evaluation_environment
from atlasops.final_dataset import load_final_questions
from atlasops.final_models import (
    CostSummary,
    ErrorCase,
    FinalEvaluationReport,
    FinalMetrics,
    FinalQuestion,
    FinalQuestionResult,
    MetricSlice,
)
from atlasops.hybrid import HybridRetrievalConfig
from atlasops.multihop import MultiHopRetrievalConfig
from atlasops.multihop_evaluation import EVALUATION_TIME
from atlasops.reranking import RerankerProvider
from atlasops.seed import (
    SeedPack,
    load_seed_pack,
)

SUPPORTED_MODES = (
    "hybrid_rerank",
    "multihop",
    "conversation_multihop",
)


def run_final_evaluation(
    *,
    retriever_mode: str = "conversation_multihop",
    seed_root: Path | None = None,
    top_k: int = 5,
    embedder: EmbeddingProvider | None = None,
    embedding_mode: str = "feature_hash",
    embedding_model: str = "BAAI/bge-m3",
    embedding_device: str | None = None,
    reranker: RerankerProvider | None = None,
    embedding_dimension: int = 128,
    collection_name: str = "atlasops_final_eval",
    min_score: float = 0.25,
    sparse_min_score: float = 3.0,
    rerank_min_score: float = 0.05,
    hybrid_config: HybridRetrievalConfig | None = None,
    multihop_config: MultiHopRetrievalConfig | None = None,
    gpu_hourly_rate_usd: float = 0.0,
) -> FinalEvaluationReport:
    if retriever_mode not in SUPPORTED_MODES:
        raise ValueError(f"unsupported retriever mode: {retriever_mode}")
    if gpu_hourly_rate_usd < 0:
        raise ValueError("gpu_hourly_rate_usd must be non-negative")
    seed = load_seed_pack(seed_root)
    questions = load_final_questions(seed)
    selected_embedder = embedder or (
        FeatureHashEmbedder(dimension=embedding_dimension)
        if embedding_mode == "feature_hash"
        else SentenceTransformerEmbeddingProvider(
            embedding_model,
            device=embedding_device,
        )
    )
    environment = prepare_evaluation_environment(
        seed,
        embedder=selected_embedder,
        collection_name=collection_name,
        min_score=min_score,
        sparse_min_score=sparse_min_score,
        rerank_min_score=rerank_min_score,
        reranker=reranker,
        hybrid_config=hybrid_config,
        multihop_config=multihop_config,
    )
    conversational = ConversationalRetrievalService(
        environment.retrievers["multihop"]
    )
    try:
        results = tuple(
            _evaluate(
                item,
                seed,
                environment,
                conversational,
                retriever_mode=retriever_mode,
                top_k=top_k,
            )
            for item in questions
        )
    finally:
        environment.session.close()
        environment.client.close()
    metrics = _aggregate(results, questions)
    errors = tuple(
        error
        for item, result in zip(questions, results, strict=True)
        if (error := _error_case(item, result)) is not None
    )
    error_summary: dict[str, int] = {}
    for error in errors:
        error_summary[error.reason] = error_summary.get(error.reason, 0) + 1
    return FinalEvaluationReport(
        retriever_mode=retriever_mode,
        top_k=top_k,
        embedding=type(selected_embedder).__name__,
        metrics=metrics,
        cost=_cost_summary(results, gpu_hourly_rate_usd),
        slices=_slices(questions, results),
        error_summary=dict(sorted(error_summary.items())),
        errors=errors,
        results=results,
    )


def _evaluate(
    item: FinalQuestion,
    seed: SeedPack,
    environment,
    conversational: ConversationalRetrievalService,
    *,
    retriever_mode: str,
    top_k: int,
) -> FinalQuestionResult:
    question = item.question
    context = seed.user_by_id(question.user_id).to_context()
    started = time.perf_counter()
    routes = 1
    resolved_query = question.question
    resolution = "baseline_no_history"
    if retriever_mode == "hybrid_rerank":
        retrieval = environment.retrievers["hybrid_rerank"].search(
            context,
            question.question,
            top_k=top_k,
            at=EVALUATION_TIME,
        )
        hits = retrieval.hits
    elif retriever_mode == "multihop":
        result = environment.retrievers["multihop"].search_with_trace(
            context,
            question.question,
            top_k=top_k,
            at=EVALUATION_TIME,
        )
        hits = result.hits
        routes = len(result.routes)
    else:
        result = conversational.search_with_trace(
            context,
            question.question,
            history=question.history,
            top_k=top_k,
            at=EVALUATION_TIME,
        )
        hits = result.retrieval.hits
        routes = len(result.retrieval.routes)
        resolved_query = result.resolved_query
        resolution = result.resolution
    latency_ms = (time.perf_counter() - started) * 1000
    retrieved = list(dict.fromkeys(hit.revision_id for hit in hits))
    expected = list(dict.fromkeys(question.expected_evidence))
    if not question.answerable:
        answer_status = "false_answer" if retrieved else "refused"
    else:
        answer_status = "answered" if retrieved else "refused"
    return FinalQuestionResult(
        question_id=question.question_id,
        suite=item.suite,
        category=question.category.value,
        answerable=question.answerable,
        expected_revision_ids=tuple(expected),
        retrieved_revision_ids=tuple(retrieved),
        resolved_query=resolved_query,
        resolution=resolution,
        recall_at_k=recall_at_k(retrieved, expected),
        ndcg_at_k=ndcg_at_k(retrieved, expected),
        reciprocal_rank=reciprocal_rank(retrieved, expected),
        full_evidence_coverage=set(expected).issubset(retrieved),
        answer_status=answer_status,
        route_count=routes,
        stale_leak_count=len(set(retrieved).intersection(question.stale_evidence)),
        forbidden_leak_count=len(
            set(retrieved).intersection(question.forbidden_evidence)
        ),
        latency_ms=round(latency_ms, 3),
    )


def _aggregate(
    results: tuple[FinalQuestionResult, ...],
    questions: tuple[FinalQuestion, ...],
) -> FinalMetrics:
    answerable = [result for result in results if result.answerable]
    no_answer = [
        result for result, item in zip(results, questions, strict=True)
        if item.question.category.value == "no_answer"
    ]
    permission = [
        result for result, item in zip(results, questions, strict=True)
        if item.question.category.value == "permission"
    ]
    latencies = [result.latency_ms for result in results]
    return FinalMetrics(
        questions=len(results),
        answerable_questions=len(answerable),
        unanswerable_questions=len(results) - len(answerable),
        retrieval_recall_at_k=_mean([result.recall_at_k for result in answerable]),
        retrieval_ndcg_at_k=_mean([result.ndcg_at_k for result in answerable]),
        retrieval_mrr=_mean([result.reciprocal_rank for result in answerable]),
        full_evidence_coverage_rate=_ratio(
            sum(result.full_evidence_coverage for result in answerable),
            len(answerable),
        ),
        multi_document_rate=_ratio(
            sum(len(set(result.retrieved_revision_ids)) >= 2 for result in results),
            len(results),
        ),
        answerable_answer_rate=_ratio(
            sum(result.answer_status == "answered" for result in answerable),
            len(answerable),
        ),
        no_answer_refusal_rate=_ratio(
            sum(result.answer_status == "refused" for result in no_answer),
            len(no_answer),
        ),
        permission_refusal_rate=_ratio(
            sum(result.answer_status == "refused" for result in permission),
            len(permission),
        ),
        forbidden_leak_count=sum(result.forbidden_leak_count for result in results),
        stale_leak_count=sum(result.stale_leak_count for result in results),
        p50_latency_ms=percentile(latencies, 0.50),
        p95_latency_ms=percentile(latencies, 0.95),
    )


def _cost_summary(
    results: tuple[FinalQuestionResult, ...],
    gpu_hourly_rate_usd: float,
) -> CostSummary:
    total_seconds = sum(result.latency_ms for result in results) / 1000
    per_query_seconds = total_seconds / len(results) if results else 0.0
    gpu_cost = total_seconds / 3600 * gpu_hourly_rate_usd
    return CostSummary(
        external_api_calls=0,
        external_api_cost_usd=0.0,
        local_retrieval_calls=sum(result.route_count for result in results),
        routes_per_query=(
            sum(result.route_count for result in results) / len(results)
            if results
            else 0.0
        ),
        gpu_compute_seconds_total=round(total_seconds, 4),
        gpu_compute_seconds_per_query=round(per_query_seconds, 6),
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        estimated_gpu_cost_usd=round(gpu_cost, 6),
        estimated_cost_per_1000_queries_usd=round(
            per_query_seconds * 1000 / 3600 * gpu_hourly_rate_usd,
            6,
        ),
    )


def _slices(
    questions: tuple[FinalQuestion, ...],
    results: tuple[FinalQuestionResult, ...],
) -> tuple[MetricSlice, ...]:
    slices: list[MetricSlice] = []
    groupings = (
        ("suite", lambda item: item.suite),
        ("category", lambda item: item.question.category.value),
    )
    for scope, key_fn in groupings:
        keys = sorted({key_fn(item) for item in questions})
        for key in keys:
            selected_results = tuple(
                result
                for item, result in zip(questions, results, strict=True)
                if key_fn(item) == key
            )
            answerable = [
                result for result in selected_results if result.answerable
            ]
            if answerable:
                outcome = _ratio(
                    sum(result.answer_status == "answered" for result in answerable),
                    len(answerable),
                )
            else:
                outcome = _ratio(
                    sum(result.answer_status == "refused" for result in selected_results),
                    len(selected_results),
                )
            slices.append(
                MetricSlice(
                    scope=scope,
                    key=key,
                    questions=len(selected_results),
                    recall_at_k=_mean(
                        [result.recall_at_k for result in answerable]
                    ),
                    ndcg_at_k=_mean(
                        [result.ndcg_at_k for result in answerable]
                    ),
                    mrr=_mean(
                        [result.reciprocal_rank for result in answerable]
                    ),
                    full_evidence_coverage_rate=_ratio(
                        sum(result.full_evidence_coverage for result in answerable),
                        len(answerable),
                    ),
                    refusal_or_answer_rate=outcome,
                )
            )
    return tuple(slices)


def _error_case(
    item: FinalQuestion,
    result: FinalQuestionResult,
) -> ErrorCase | None:
    if result.stale_leak_count:
        reason = "stale_revision_leak"
    elif result.forbidden_leak_count:
        reason = "forbidden_leak"
    elif not result.answerable and result.answer_status == "false_answer":
        reason = "unanswerable_false_answer"
    elif result.answerable and not result.full_evidence_coverage:
        if not result.retrieved_revision_ids:
            reason = "no_evidence"
        elif result.recall_at_k == 0:
            reason = "miss_all_gold"
        else:
            reason = "partial_gold_evidence"
    else:
        return None
    return ErrorCase(
        question_id=result.question_id,
        suite=item.suite,
        category=result.category,
        reason=reason,
        recall_at_k=result.recall_at_k,
        expected_revision_ids=result.expected_revision_ids,
        retrieved_revision_ids=result.retrieved_revision_ids,
    )


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def main() -> None:
    from atlasops.final_evaluation_cli import main as cli_main

    cli_main()


if __name__ == "__main__":
    main()
