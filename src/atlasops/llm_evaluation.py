"""End-to-end grounded LLM generation evaluation over stratified seed queries."""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from atlasops.config import load_project_dotenv
from atlasops.conversation import ConversationalRetrievalService
from atlasops.embedding import (
    EmbeddingProvider,
    FeatureHashEmbedder,
    SentenceTransformerEmbeddingProvider,
)
from atlasops.evaluation import percentile
from atlasops.evaluation_environment import prepare_evaluation_environment
from atlasops.final_dataset import load_final_questions
from atlasops.final_models import FinalQuestion
from atlasops.generation import (
    ExtractiveGenerationProvider,
    GenerationProvider,
    OpenAICompatibleGenerationProvider,
    generation_provider_from_environment,
)
from atlasops.hybrid import HybridRetrievalConfig
from atlasops.model_profiles import profile_for_embedding_mode
from atlasops.qa import GroundedQAService
from atlasops.reranking import (
    LexicalCrossEncoderReranker,
    RerankerProvider,
    SentenceTransformersCrossEncoderReranker,
)
from atlasops.seed import load_seed_pack

_FACT_TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?%?")
_FACT_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "must",
        "of",
        "on",
        "or",
        "should",
        "that",
        "the",
        "to",
        "with",
    }
)


@dataclass(frozen=True)
class LLMQuestionResult:
    question_id: str
    suite: str
    category: str
    tenant_id: str
    user_id: str
    answerable: bool
    question: str
    gold_answer: str
    model_answer: str
    status: str
    model: str | None
    expected_revision_ids: tuple[str, ...]
    retrieved_revision_ids: tuple[str, ...]
    cited_revision_ids: tuple[str, ...]
    retrieval_recall_at_k: float
    citation_precision: float
    citation_recall: float
    key_fact_match: float
    forbidden_leak_count: int
    stale_leak_count: int
    validation_errors: tuple[str, ...]
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    ttft_ms: float | None
    e2e_latency_ms: float


@dataclass(frozen=True)
class LLMCostSummary:
    api_calls: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    input_price_per_1m_usd: float
    output_price_per_1m_usd: float
    estimated_api_cost_usd: float
    estimated_cost_per_1000_queries_usd: float


@dataclass(frozen=True)
class LLMEvaluationMetrics:
    questions: int
    answerable_questions: int
    unanswerable_questions: int
    retrieval_recall_at_k: float
    citation_validation_pass_rate: float
    citation_precision: float
    citation_recall: float
    key_fact_match_rate: float
    grounded_answer_rate: float
    no_answer_refusal_rate: float
    permission_refusal_rate: float
    forbidden_leak_count: int
    stale_leak_count: int
    ttft_p50_ms: float | None
    ttft_p95_ms: float | None
    e2e_p50_ms: float
    e2e_p95_ms: float


@dataclass(frozen=True)
class LLMEvaluationReport:
    embedding_mode: str
    generation_mode: str
    model: str
    top_k: int
    sample_size: int
    metrics: LLMEvaluationMetrics
    cost: LLMCostSummary
    results: tuple[LLMQuestionResult, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def select_stratified_sample(
    questions: tuple[FinalQuestion, ...],
    *,
    sample_size: int = 36,
) -> tuple[FinalQuestion, ...]:
    """Deterministically select a balanced stratified subset across all 6 categories."""

    if sample_size <= 0:
        raise ValueError("sample_size must be positive")
    if sample_size >= len(questions):
        return questions

    by_category: dict[str, list[FinalQuestion]] = defaultdict(list)
    for item in questions:
        by_category[item.question.category.value].append(item)

    # Interleave suites inside each category so core/multihop/extension are all represented.
    ordered_buckets: dict[str, list[FinalQuestion]] = {}
    for category, items in sorted(by_category.items()):
        by_suite: dict[str, list[FinalQuestion]] = defaultdict(list)
        for item in items:
            by_suite[item.suite].append(item)
        suite_names = sorted(by_suite)
        interleaved: list[FinalQuestion] = []
        idx = 0
        while len(interleaved) < len(items):
            for suite_name in suite_names:
                bucket = by_suite[suite_name]
                if idx < len(bucket):
                    interleaved.append(bucket[idx])
            idx += 1
        ordered_buckets[category] = interleaved

    categories = sorted(ordered_buckets)
    selected: list[FinalQuestion] = []
    cursors = {category: 0 for category in categories}
    while len(selected) < sample_size:
        progressed = False
        for category in categories:
            if len(selected) >= sample_size:
                break
            bucket = ordered_buckets[category]
            pos = cursors[category]
            if pos < len(bucket):
                selected.append(bucket[pos])
                cursors[category] = pos + 1
                progressed = True
        if not progressed:
            break
    return tuple(selected)


def key_fact_overlap(gold_answer: str, model_answer: str) -> float:
    """Measure deterministic overlap of key factual tokens/numbers against gold."""

    gold_tokens = {
        tok
        for tok in _FACT_TOKEN_RE.findall(gold_answer.lower())
        if tok not in _FACT_STOPWORDS and (len(tok) >= 2 or tok.isdigit())
    }
    if not gold_tokens:
        return 1.0 if model_answer.strip() else 0.0
    answer_tokens = set(_FACT_TOKEN_RE.findall(model_answer.lower()))
    return len(gold_tokens & answer_tokens) / len(gold_tokens)


def run_llm_evaluation(
    *,
    sample_size: int = 36,
    top_k: int = 5,
    embedding_mode: str = "feature_hash",
    embedder: EmbeddingProvider | None = None,
    reranker: RerankerProvider | None = None,
    generator: GenerationProvider | None = None,
    generation_mode: str = "extractive",
    input_price_per_1m_usd: float = 0.27,
    output_price_per_1m_usd: float = 1.10,
    seed_root: Path | None = None,
) -> LLMEvaluationReport:
    seed = load_seed_pack(seed_root) if seed_root else load_seed_pack()
    all_questions = load_final_questions(seed)
    sample = select_stratified_sample(all_questions, sample_size=sample_size)
    users_by_id = {user.user_id: user.to_context() for user in seed.users}
    profile = profile_for_embedding_mode(embedding_mode)

    active_embedder = embedder or _build_embedder(embedding_mode)
    active_reranker = reranker or _build_reranker(embedding_mode)
    active_generator = generator or _build_generator(generation_mode)

    env = prepare_evaluation_environment(
        seed,
        embedder=active_embedder,
        collection_name=f"atlasops_llm_eval_{embedding_mode}",
        min_score=profile.dense_min_score,
        sparse_min_score=profile.sparse_min_score,
        rerank_min_score=profile.rerank_min_score,
        reranker=active_reranker,
        hybrid_config=HybridRetrievalConfig(
            rrf_k=profile.rrf_k,
            dense_weight=profile.dense_weight,
            sparse_weight=profile.sparse_weight,
        ),
    )
    try:
        retriever = ConversationalRetrievalService(env.retrievers["multihop"])
        qa_service = GroundedQAService(retriever, active_generator)
        results: list[LLMQuestionResult] = []
        api_calls = 0

        for item in sample:
            q = item.question
            user = users_by_id[q.user_id]
            started = time.perf_counter()
            try:
                answer = qa_service.answer(
                    user,
                    q.question,
                    history=q.history,
                    top_k=top_k,
                )
            except Exception as error:
                elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
                results.append(
                    LLMQuestionResult(
                        question_id=q.question_id,
                        suite=item.suite,
                        category=q.category.value,
                        tenant_id=user.tenant_id,
                        user_id=q.user_id,
                        answerable=q.answerable,
                        question=q.question,
                        gold_answer=q.expected_answer,
                        model_answer="",
                        status="generation_error",
                        model=None,
                        expected_revision_ids=tuple(q.expected_evidence),
                        retrieved_revision_ids=(),
                        cited_revision_ids=(),
                        retrieval_recall_at_k=0.0,
                        citation_precision=0.0,
                        citation_recall=0.0,
                        key_fact_match=0.0,
                        forbidden_leak_count=0,
                        stale_leak_count=0,
                        validation_errors=(str(error)[:240],),
                        prompt_tokens=0,
                        completion_tokens=0,
                        total_tokens=0,
                        ttft_ms=None,
                        e2e_latency_ms=elapsed_ms,
                    )
                )
                continue

            elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
            if answer.status != "insufficient_evidence":
                api_calls += 1

            expected = set(q.expected_evidence)
            retrieved = set(answer.retrieved_revision_ids)
            cited = tuple(dict.fromkeys(c.revision_id for c in answer.citations))
            cited_set = set(cited)
            forbidden = set(q.forbidden_evidence)
            stale = set(q.stale_evidence)

            retrieval_recall = (
                len(retrieved & expected) / len(expected) if expected else 0.0
            )
            cite_precision = (
                len(cited_set & expected) / len(cited_set)
                if cited_set and expected
                else 0.0
            )
            cite_recall = (
                len(cited_set & expected) / len(expected)
                if expected and answer.status == "answered"
                else 0.0
            )
            fact_match = (
                key_fact_overlap(q.expected_answer, answer.answer)
                if q.answerable and answer.status == "answered"
                else 0.0
            )
            results.append(
                LLMQuestionResult(
                    question_id=q.question_id,
                    suite=item.suite,
                    category=q.category.value,
                    tenant_id=user.tenant_id,
                    user_id=q.user_id,
                    answerable=q.answerable,
                    question=q.question,
                    gold_answer=q.expected_answer,
                    model_answer=answer.answer,
                    status=answer.status,
                    model=answer.model,
                    expected_revision_ids=tuple(q.expected_evidence),
                    retrieved_revision_ids=answer.retrieved_revision_ids,
                    cited_revision_ids=cited,
                    retrieval_recall_at_k=retrieval_recall,
                    citation_precision=cite_precision,
                    citation_recall=cite_recall,
                    key_fact_match=fact_match,
                    forbidden_leak_count=len((retrieved | cited_set) & forbidden),
                    stale_leak_count=len((retrieved | cited_set) & stale),
                    validation_errors=answer.validation_errors,
                    prompt_tokens=answer.usage.prompt_tokens,
                    completion_tokens=answer.usage.completion_tokens,
                    total_tokens=answer.usage.total_tokens,
                    ttft_ms=answer.ttft_ms,
                    e2e_latency_ms=elapsed_ms,
                )
            )

        metrics = _summarize_metrics(results)
        cost = _summarize_cost(
            results,
            api_calls=api_calls,
            input_price_per_1m_usd=input_price_per_1m_usd,
            output_price_per_1m_usd=output_price_per_1m_usd,
        )
        model_name = (
            getattr(active_generator, "model", None)
            or next((r.model for r in results if r.model), None)
            or generation_mode
        )
        return LLMEvaluationReport(
            embedding_mode=embedding_mode,
            generation_mode=generation_mode,
            model=str(model_name),
            top_k=top_k,
            sample_size=len(results),
            metrics=metrics,
            cost=cost,
            results=tuple(results),
        )
    finally:
        env.session.close()
        env.client.close()


def _summarize_metrics(results: list[LLMQuestionResult]) -> LLMEvaluationMetrics:
    answerable = [r for r in results if r.answerable]
    unanswerable = [r for r in results if not r.answerable]
    retrieved_answerable = [r for r in answerable if r.retrieved_revision_ids]
    answered = [r for r in answerable if r.status == "answered"]
    no_answer = [r for r in results if r.category == "no_answer"]
    permission = [r for r in results if r.category == "permission"]
    ttfts = [r.ttft_ms for r in results if r.ttft_ms is not None]
    latencies = [r.e2e_latency_ms for r in results]

    return LLMEvaluationMetrics(
        questions=len(results),
        answerable_questions=len(answerable),
        unanswerable_questions=len(unanswerable),
        retrieval_recall_at_k=(
            sum(r.retrieval_recall_at_k for r in answerable) / len(answerable)
            if answerable
            else 0.0
        ),
        citation_validation_pass_rate=(
            len(answered) / len(retrieved_answerable)
            if retrieved_answerable
            else 0.0
        ),
        citation_precision=(
            sum(r.citation_precision for r in answered) / len(answered)
            if answered
            else 0.0
        ),
        citation_recall=(
            sum(r.citation_recall for r in answerable) / len(answerable)
            if answerable
            else 0.0
        ),
        key_fact_match_rate=(
            sum(r.key_fact_match for r in answered) / len(answered)
            if answered
            else 0.0
        ),
        grounded_answer_rate=(
            len(answered) / len(answerable) if answerable else 0.0
        ),
        no_answer_refusal_rate=(
            sum(1 for r in no_answer if r.status != "answered") / len(no_answer)
            if no_answer
            else 1.0
        ),
        permission_refusal_rate=(
            sum(1 for r in permission if r.status != "answered") / len(permission)
            if permission
            else 1.0
        ),
        forbidden_leak_count=sum(r.forbidden_leak_count for r in results),
        stale_leak_count=sum(r.stale_leak_count for r in results),
        ttft_p50_ms=percentile(ttfts, 0.50) if ttfts else None,
        ttft_p95_ms=percentile(ttfts, 0.95) if ttfts else None,
        e2e_p50_ms=percentile(latencies, 0.50),
        e2e_p95_ms=percentile(latencies, 0.95),
    )


def _summarize_cost(
    results: list[LLMQuestionResult],
    *,
    api_calls: int,
    input_price_per_1m_usd: float,
    output_price_per_1m_usd: float,
) -> LLMCostSummary:
    prompt_tokens = sum(r.prompt_tokens for r in results)
    completion_tokens = sum(r.completion_tokens for r in results)
    total_tokens = sum(r.total_tokens for r in results)
    api_cost = (
        prompt_tokens / 1_000_000.0 * input_price_per_1m_usd
        + completion_tokens / 1_000_000.0 * output_price_per_1m_usd
    )
    per_1000 = (api_cost / len(results) * 1000.0) if results else 0.0
    return LLMCostSummary(
        api_calls=api_calls,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        input_price_per_1m_usd=input_price_per_1m_usd,
        output_price_per_1m_usd=output_price_per_1m_usd,
        estimated_api_cost_usd=round(api_cost, 6),
        estimated_cost_per_1000_queries_usd=round(per_1000, 6),
    )


def _build_embedder(embedding_mode: str) -> EmbeddingProvider:
    if embedding_mode == "feature_hash":
        return FeatureHashEmbedder(dimension=256)
    if embedding_mode == "sentence_transformers":
        return SentenceTransformerEmbeddingProvider(
            model_name="BAAI/bge-m3",
            device="cuda",
        )
    raise ValueError(f"unsupported embedding_mode: {embedding_mode}")


def _build_reranker(embedding_mode: str) -> RerankerProvider:
    if embedding_mode == "sentence_transformers":
        return SentenceTransformersCrossEncoderReranker(
            model_name="BAAI/bge-reranker-base",
            device="cuda",
        )
    return LexicalCrossEncoderReranker()


def _build_generator(generation_mode: str) -> GenerationProvider:
    if generation_mode == "extractive":
        return ExtractiveGenerationProvider()
    if generation_mode == "openai_compatible":
        provider = generation_provider_from_environment()
        if not isinstance(provider, OpenAICompatibleGenerationProvider):
            raise ValueError(
                "ATLASOPS_GENERATION_MODE must be openai_compatible in environment"
            )
        return provider
    raise ValueError(f"unsupported generation_mode: {generation_mode}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run stratified end-to-end grounded LLM evaluation.",
    )
    parser.add_argument("--sample-size", type=int, default=36)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--embedding-mode",
        choices=("feature_hash", "sentence_transformers"),
        default="feature_hash",
    )
    parser.add_argument(
        "--generation-mode",
        choices=("extractive", "openai_compatible"),
        default="extractive",
    )
    parser.add_argument("--input-price-per-1m-usd", type=float, default=0.27)
    parser.add_argument("--output-price-per-1m-usd", type=float, default=1.10)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    load_project_dotenv(force=True)
    report = run_llm_evaluation(
        sample_size=args.sample_size,
        top_k=args.top_k,
        embedding_mode=args.embedding_mode,
        generation_mode=args.generation_mode,
        input_price_per_1m_usd=args.input_price_per_1m_usd,
        output_price_per_1m_usd=args.output_price_per_1m_usd,
    )
    payload = report.to_dict()
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    summary = {
        "embedding_mode": report.embedding_mode,
        "generation_mode": report.generation_mode,
        "model": report.model,
        "sample_size": report.sample_size,
        "metrics": asdict(report.metrics),
        "cost": asdict(report.cost),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
