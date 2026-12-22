"""Repeatable evaluation for multi-turn and conflict-aware multi-hop retrieval."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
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
from atlasops.hybrid import HybridRetrievalConfig
from atlasops.multihop import MultiHopRetrievalConfig
from atlasops.reranking import RerankerProvider
from atlasops.seed import (
    EvalQuestion,
    SeedPack,
    load_seed_pack,
    load_supplemental_questions,
)

EVALUATION_TIME = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
SUPPORTED_RETRIEVER_MODES = (
    "hybrid_rerank",
    "multihop",
    "conversation_multihop",
)


@dataclass(frozen=True)
class MultiHopQuestionEvaluation:
    question_id: str
    category: str
    expected_revision_ids: tuple[str, ...]
    retrieved_revision_ids: tuple[str, ...]
    resolved_query: str
    resolution: str
    recall_at_k: float
    ndcg_at_k: float
    reciprocal_rank: float
    full_evidence_coverage: bool
    fused_evidence_count: int
    stale_leak_count: int
    latency_ms: float


@dataclass(frozen=True)
class MultiHopEvaluationMetrics:
    questions: int
    multi_hop_questions: int
    conversation_questions: int
    conflict_questions: int
    retrieval_recall_at_k: float
    retrieval_ndcg_at_k: float
    retrieval_mrr: float
    full_evidence_coverage_rate: float
    multi_document_rate: float
    reference_resolution_rate: float
    stale_leak_count: int
    p50_latency_ms: float
    p95_latency_ms: float


@dataclass(frozen=True)
class MultiHopEvaluationReport:
    retriever_mode: str
    top_k: int
    embedding: str
    metrics: MultiHopEvaluationMetrics
    results: tuple[MultiHopQuestionEvaluation, ...]


def load_multihop_questions(
    seed: SeedPack,
    *,
    filename: str = "multihop_questions.jsonl",
) -> tuple[EvalQuestion, ...]:
    return load_supplemental_questions(seed, filename)


def run_multihop_evaluation(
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
    collection_name: str = "atlasops_multihop_eval",
    min_score: float = 0.25,
    sparse_min_score: float = 3.0,
    rerank_min_score: float = 0.05,
    hybrid_config: HybridRetrievalConfig | None = None,
    multihop_config: MultiHopRetrievalConfig | None = None,
) -> MultiHopEvaluationReport:
    if retriever_mode not in SUPPORTED_RETRIEVER_MODES:
        raise ValueError(f"unsupported retriever mode: {retriever_mode}")
    seed = load_seed_pack(seed_root)
    questions = load_multihop_questions(seed)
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
            _evaluate_question(
                question,
                seed,
                environment,
                conversational,
                retriever_mode=retriever_mode,
                top_k=top_k,
            )
            for question in questions
        )
    finally:
        environment.session.close()
        environment.client.close()
    return MultiHopEvaluationReport(
        retriever_mode=retriever_mode,
        top_k=top_k,
        embedding=type(selected_embedder).__name__,
        metrics=_aggregate(results, questions),
        results=results,
    )


def _evaluate_question(
    question: EvalQuestion,
    seed: SeedPack,
    environment,
    conversational: ConversationalRetrievalService,
    *,
    retriever_mode: str,
    top_k: int,
) -> MultiHopQuestionEvaluation:
    context = seed.user_by_id(question.user_id).to_context()
    started = time.perf_counter()
    resolved_query = question.question
    resolution = "baseline_no_history"
    fused_count = 0
    if retriever_mode == "hybrid_rerank":
        retrieval = environment.retrievers["hybrid_rerank"].search(
            context,
            question.question,
            top_k=top_k,
            at=EVALUATION_TIME,
        )
        hits = retrieval.hits
    elif retriever_mode == "multihop":
        retrieval = environment.retrievers["multihop"].search_with_trace(
            context,
            question.question,
            top_k=top_k,
            at=EVALUATION_TIME,
        )
        hits = retrieval.hits
        fused_count = len(retrieval.fused_evidence)
    else:
        result = conversational.search_with_trace(
            context,
            question.question,
            history=question.history,
            top_k=top_k,
            at=EVALUATION_TIME,
        )
        resolved_query = result.resolved_query
        resolution = result.resolution
        hits = result.retrieval.hits
        fused_count = len(result.retrieval.fused_evidence)
    latency_ms = (time.perf_counter() - started) * 1000

    retrieved_ids = list(dict.fromkeys(hit.revision_id for hit in hits))
    expected_ids = list(dict.fromkeys(question.expected_evidence))
    stale_leaks = set(retrieved_ids).intersection(question.stale_evidence)
    return MultiHopQuestionEvaluation(
        question_id=question.question_id,
        category=question.category.value,
        expected_revision_ids=tuple(expected_ids),
        retrieved_revision_ids=tuple(retrieved_ids),
        resolved_query=resolved_query,
        resolution=resolution,
        recall_at_k=recall_at_k(retrieved_ids, expected_ids),
        ndcg_at_k=ndcg_at_k(retrieved_ids, expected_ids),
        reciprocal_rank=reciprocal_rank(retrieved_ids, expected_ids),
        full_evidence_coverage=set(expected_ids).issubset(retrieved_ids),
        fused_evidence_count=fused_count,
        stale_leak_count=len(stale_leaks),
        latency_ms=round(latency_ms, 3),
    )


def _aggregate(
    results: tuple[MultiHopQuestionEvaluation, ...],
    questions: tuple[EvalQuestion, ...],
) -> MultiHopEvaluationMetrics:
    conversation_results = [
        result
        for result, question in zip(results, questions, strict=True)
        if question.history
    ]
    resolved = sum(
        result.resolution in {"pronoun_resolution", "elliptical_context"}
        for result in conversation_results
    )
    return MultiHopEvaluationMetrics(
        questions=len(results),
        multi_hop_questions=sum(
            question.category.value == "multi_hop" for question in questions
        ),
        conversation_questions=sum(bool(question.history) for question in questions),
        conflict_questions=sum(bool(question.stale_evidence) for question in questions),
        retrieval_recall_at_k=_mean([result.recall_at_k for result in results]),
        retrieval_ndcg_at_k=_mean([result.ndcg_at_k for result in results]),
        retrieval_mrr=_mean([result.reciprocal_rank for result in results]),
        full_evidence_coverage_rate=_ratio(
            sum(result.full_evidence_coverage for result in results),
            len(results),
        ),
        multi_document_rate=_ratio(
            sum(
                len(set(result.retrieved_revision_ids)) >= 2
                for result in results
            ),
            len(results),
        ),
        reference_resolution_rate=_ratio(resolved, len(conversation_results)),
        stale_leak_count=sum(result.stale_leak_count for result in results),
        p50_latency_ms=percentile(
            [result.latency_ms for result in results],
            0.50,
        ),
        p95_latency_ms=percentile(
            [result.latency_ms for result in results],
            0.95,
        ),
    )


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def main() -> None:
    from atlasops.multihop_evaluation_cli import main as cli_main

    cli_main()


if __name__ == "__main__":
    main()
