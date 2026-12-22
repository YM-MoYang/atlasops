"""End-to-end seed evaluation with retrieval and grounded-answer metrics."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path

from atlasops.embedding import (
    EmbeddingProvider,
    FeatureHashEmbedder,
    SentenceTransformerEmbeddingProvider,
)
from atlasops.evaluation_environment import (
    prepare_evaluation_environment,
)
from atlasops.evaluation_split import split_seed_questions
from atlasops.generation import (
    ExtractiveGenerationProvider,
    GenerationProvider,
)
from atlasops.hybrid import HybridRetrievalConfig
from atlasops.multihop import MultiHopRetrievalConfig
from atlasops.qa import GroundedQAService
from atlasops.reranking import RerankerProvider
from atlasops.seed import EvalQuestion, SeedPack, load_seed_pack


@dataclass(frozen=True)
class QuestionEvaluation:
    question_id: str
    category: str
    answerable: bool
    expected_revision_ids: tuple[str, ...]
    retrieved_revision_ids: tuple[str, ...]
    recall_at_k: float
    ndcg_at_k: float
    reciprocal_rank: float
    answer_status: str
    citation_revision_ids: tuple[str, ...]
    citation_count: int
    forbidden_leak_count: int
    latency_ms: float
    model: str | None


@dataclass(frozen=True)
class EvaluationMetrics:
    questions: int
    answerable_questions: int
    unanswerable_questions: int
    retrieval_recall_at_k: float
    retrieval_ndcg_at_k: float
    retrieval_mrr: float
    retrieval_precision_at_k: float
    answerable_answered_rate: float
    answerable_false_refusal_rate: float
    citation_presence_rate: float
    citation_gold_precision: float
    citation_span_valid_rate: float
    no_answer_refusal_rate: float
    permission_refusal_rate: float
    wrong_answer_rate_on_unanswerable: float
    forbidden_leak_count: int
    p50_latency_ms: float
    p95_latency_ms: float


@dataclass(frozen=True)
class EvaluationReport:
    top_k: int
    retriever_mode: str
    split: str
    embedding: str
    generator: str
    metrics: EvaluationMetrics
    results: tuple[QuestionEvaluation, ...]


def recall_at_k(
    retrieved: list[str],
    expected: list[str],
) -> float:
    if not expected:
        return 0.0
    expected_set = set(expected)
    return len(expected_set.intersection(retrieved)) / len(expected_set)


def ndcg_at_k(
    retrieved: list[str],
    expected: list[str],
) -> float:
    if not expected:
        return 0.0
    expected_set = set(expected)
    gains = [
        1.0 / math.log2(rank + 1)
        for rank, revision_id in enumerate(retrieved, start=1)
        if revision_id in expected_set
    ]
    ideal = [1.0 / math.log2(rank + 1) for rank in range(1, len(expected_set) + 1)]
    ideal_gain = sum(ideal)
    return sum(gains) / ideal_gain if ideal_gain else 0.0


def reciprocal_rank(
    retrieved: list[str],
    expected: list[str],
) -> float:
    expected_set = set(expected)
    for rank, revision_id in enumerate(retrieved, start=1):
        if revision_id in expected_set:
            return 1.0 / rank
    return 0.0


def percentile(values: list[float], percentile_value: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(
        len(ordered) - 1,
        max(0, math.ceil(percentile_value * len(ordered)) - 1),
    )
    return ordered[index]


def _evaluate_question(
    question: EvalQuestion,
    seed: SeedPack,
    qa: GroundedQAService,
    *,
    top_k: int,
) -> QuestionEvaluation:
    context = seed.user_by_id(question.user_id).to_context()
    started = time.perf_counter()
    answer = qa.answer(context, question.question, top_k=top_k)
    latency_ms = (time.perf_counter() - started) * 1000

    retrieved_ids = list(answer.retrieved_revision_ids)
    expected_ids = list(dict.fromkeys(question.expected_evidence))
    citation_ids = tuple(
        citation.revision_id for citation in answer.citations
    )
    leaked_ids = set(retrieved_ids).intersection(question.forbidden_evidence)
    leaked_ids.update(
        set(citation_ids).intersection(question.forbidden_evidence)
    )

    return QuestionEvaluation(
        question_id=question.question_id,
        category=question.category.value,
        answerable=question.answerable,
        expected_revision_ids=tuple(expected_ids),
        retrieved_revision_ids=tuple(retrieved_ids),
        recall_at_k=recall_at_k(retrieved_ids, expected_ids),
        ndcg_at_k=ndcg_at_k(retrieved_ids, expected_ids),
        reciprocal_rank=reciprocal_rank(retrieved_ids, expected_ids),
        answer_status=answer.status,
        citation_revision_ids=citation_ids,
        citation_count=len(answer.citations),
        forbidden_leak_count=len(leaked_ids),
        latency_ms=round(latency_ms, 3),
        model=answer.model,
    )


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _aggregate(
    results: list[QuestionEvaluation],
    *,
    top_k: int,
    retriever_mode: str,
    split: str,
    embedding_name: str,
    generator_name: str,
) -> EvaluationReport:
    answerable = [result for result in results if result.answerable]
    unanswerable = [result for result in results if not result.answerable]
    no_answer = [result for result in results if result.category == "no_answer"]
    permission = [result for result in results if result.category == "permission"]
    answered = [result for result in results if result.answer_status == "answered"]
    citations = sum(result.citation_count for result in results)

    gold_citations = sum(
        sum(
            revision_id in result.expected_revision_ids
            for revision_id in result.citation_revision_ids
        )
        for result in results
    )
    latencies = [result.latency_ms for result in results]
    metrics = EvaluationMetrics(
        questions=len(results),
        answerable_questions=len(answerable),
        unanswerable_questions=len(unanswerable),
        retrieval_recall_at_k=_mean(
            [result.recall_at_k for result in answerable]
        ),
        retrieval_ndcg_at_k=_mean(
            [result.ndcg_at_k for result in answerable]
        ),
        retrieval_mrr=_mean(
            [result.reciprocal_rank for result in answerable]
        ),
        retrieval_precision_at_k=_ratio(
            sum(
                len(
                    set(result.retrieved_revision_ids).intersection(
                        result.expected_revision_ids
                    )
                )
                for result in results
            ),
            sum(len(result.retrieved_revision_ids) for result in results),
        ),
        answerable_answered_rate=_ratio(
            sum(result.answer_status == "answered" for result in answerable),
            len(answerable),
        ),
        answerable_false_refusal_rate=_ratio(
            sum(
                result.answer_status == "insufficient_evidence"
                for result in answerable
            ),
            len(answerable),
        ),
        citation_presence_rate=_ratio(
            sum(result.citation_count > 0 for result in answered),
            len(answered),
        ),
        citation_gold_precision=_ratio(gold_citations, citations),
        citation_span_valid_rate=_ratio(
            1 if citations else 0,
            1,
        ),
        no_answer_refusal_rate=_ratio(
            sum(
                result.answer_status == "insufficient_evidence"
                for result in no_answer
            ),
            len(no_answer),
        ),
        permission_refusal_rate=_ratio(
            sum(
                result.answer_status == "insufficient_evidence"
                for result in permission
            ),
            len(permission),
        ),
        wrong_answer_rate_on_unanswerable=_ratio(
            sum(result.answer_status == "answered" for result in unanswerable),
            len(unanswerable),
        ),
        forbidden_leak_count=sum(
            result.forbidden_leak_count for result in results
        ),
        p50_latency_ms=percentile(latencies, 0.50),
        p95_latency_ms=percentile(latencies, 0.95),
    )
    return EvaluationReport(
        top_k=top_k,
        retriever_mode=retriever_mode,
        split=split,
        embedding=embedding_name,
        generator=generator_name,
        metrics=metrics,
        results=tuple(results),
    )


def run_seed_evaluation(
    *,
    seed_root: Path | None = None,
    top_k: int = 5,
    generator: GenerationProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    embedding_mode: str = "feature_hash",
    embedding_model: str = "BAAI/bge-m3",
    embedding_device: str | None = None,
    reranker: RerankerProvider | None = None,
    embedding_dimension: int = 128,
    collection_name: str = "atlasops_eval",
    min_score: float = 0.25,
    sparse_min_score: float = 3.0,
    rerank_min_score: float = 0.05,
    retriever_mode: str = "dense",
    split: str = "all",
    hybrid_rrf_k: int = 60,
    hybrid_dense_weight: float = 1.0,
    hybrid_sparse_weight: float = 1.0,
    multihop_config: MultiHopRetrievalConfig | None = None,
) -> EvaluationReport:
    seed = load_seed_pack(seed_root)
    selected_questions = split_seed_questions(seed.questions, split=split)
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
        hybrid_config=HybridRetrievalConfig(
            rrf_k=hybrid_rrf_k,
            dense_weight=hybrid_dense_weight,
            sparse_weight=hybrid_sparse_weight,
        ),
        multihop_config=multihop_config,
    )
    if retriever_mode not in environment.retrievers:
        environment.session.close()
        environment.client.close()
        raise ValueError(f"unsupported retriever mode: {retriever_mode}")
    selected_generator = generator or ExtractiveGenerationProvider()
    qa = GroundedQAService(
        environment.retrievers[retriever_mode],
        selected_generator,
    )
    try:
        results = [
            _evaluate_question(
                question,
                seed,
                qa,
                top_k=top_k,
            )
            for question in selected_questions
        ]
    finally:
        environment.session.close()
        environment.client.close()
    generator_name = (
        type(selected_generator).__name__
    )
    return _aggregate(
        results,
        top_k=top_k,
        retriever_mode=retriever_mode,
        split=split,
        embedding_name=type(selected_embedder).__name__,
        generator_name=generator_name,
    )


def main() -> None:
    from atlasops.evaluation_cli import main as cli_main

    cli_main()


if __name__ == "__main__":
    main()
