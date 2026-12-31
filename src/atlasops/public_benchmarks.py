"""Public external RAG benchmark evaluators with Bootstrap 95% CI."""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from atlasops.access import UserContext
from atlasops.config import load_project_dotenv
from atlasops.conversation import ConversationQueryResolver
from atlasops.embedding import (
    EmbeddingProvider,
    FeatureHashEmbedder,
    SentenceTransformerEmbeddingProvider,
)
from atlasops.evaluation import percentile
from atlasops.generation import (
    ExtractiveGenerationProvider,
    GenerationProvider,
    OpenAICompatibleGenerationProvider,
    generation_provider_from_environment,
)
from atlasops.multihop import MultiHopRetrievalConfig, MultiHopRetrievalService
from atlasops.public_benchmark_loaders import (
    BeirDataset,
    CanardExample,
    HotpotExample,
    PublicDocument,
    default_benchmarks_root,
    download_beir_dataset,
    download_canard_test,
    download_hotpotqa_validation,
    load_beir_dataset,
    load_canard_dataset,
    load_hotpotqa_dataset,
)
from atlasops.qa import GroundedQAService
from atlasops.reranking import (
    LexicalCrossEncoderReranker,
    RerankerProvider,
    SentenceTransformersCrossEncoderReranker,
)
from atlasops.retrieval import RetrievalCandidate, RetrievalResult
from atlasops.sparse import BM25SparseIndex, SparseDocument, tokenize_for_bm25

_PUBLIC_USER = UserContext(
    tenant_id="public-bench",
    user_id="bench-eval",
    groups=frozenset({"public"}),
)
_PUBLIC_NOW = datetime(2026, 12, 31, 0, 0, tzinfo=UTC)
_WORD_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class ConfidenceInterval:
    mean: float
    ci95_low: float
    ci95_high: float


def bootstrap_ci(
    values: list[float],
    *,
    resamples: int = 1000,
    seed: int = 42,
) -> ConfidenceInterval:
    if not values:
        return ConfidenceInterval(0.0, 0.0, 0.0)
    mean = sum(values) / len(values)
    if len(values) == 1:
        return ConfidenceInterval(round(mean, 4), round(mean, 4), round(mean, 4))
    rng = random.Random(seed)
    n = len(values)
    means = sorted(
        sum(values[rng.randrange(n)] for _ in range(n)) / n
        for _ in range(resamples)
    )
    low = means[int(0.025 * resamples)]
    high = means[min(resamples - 1, int(0.975 * resamples))]
    return ConfidenceInterval(round(mean, 4), round(low, 4), round(high, 4))


def _ndcg_at_k(ranked_ids: list[str], relevant: dict[str, int], k: int) -> float:
    dcg = 0.0
    for idx, doc_id in enumerate(ranked_ids[:k], start=1):
        rel = relevant.get(doc_id, 0)
        if rel > 0:
            dcg += (2**rel - 1) / math.log2(idx + 1)
    ideal_rels = sorted(relevant.values(), reverse=True)[:k]
    idcg = sum(
        (2**rel - 1) / math.log2(idx + 1)
        for idx, rel in enumerate(ideal_rels, start=1)
        if rel > 0
    )
    return (dcg / idcg) if idcg > 0 else 0.0


def _recall_at_k(ranked_ids: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    return len(set(ranked_ids[:k]) & relevant) / len(relevant)


def _mrr_at_k(ranked_ids: list[str], relevant: set[str], k: int) -> float:
    for idx, doc_id in enumerate(ranked_ids[:k], start=1):
        if doc_id in relevant:
            return 1.0 / idx
    return 0.0


def _rrf_fuse(
    dense_ids: list[str],
    sparse_ids: list[str],
    *,
    rrf_k: int = 60,
    dense_weight: float = 1.0,
    sparse_weight: float = 1.0,
    limit: int = 20,
) -> list[str]:
    scores: dict[str, float] = {}
    for rank, doc_id in enumerate(dense_ids, start=1):
        scores[doc_id] = scores.get(doc_id, 0.0) + dense_weight / (rrf_k + rank)
    for rank, doc_id in enumerate(sparse_ids, start=1):
        scores[doc_id] = scores.get(doc_id, 0.0) + sparse_weight / (rrf_k + rank)
    return [doc_id for doc_id, _ in sorted(scores.items(), key=lambda x: (-x[1], x[0]))[:limit]]


def _build_bm25(docs: tuple[PublicDocument, ...]) -> BM25SparseIndex:
    index = BM25SparseIndex()
    sparse_docs: list[SparseDocument] = []
    for doc in docs:
        full_text = f"{doc.title} {doc.text}".strip()
        tokens = tokenize_for_bm25(full_text)
        tf: dict[str, int] = {}
        for tok in tokens:
            tf[tok] = tf.get(tok, 0) + 1
        sparse_docs.append(
            SparseDocument(
                chunk_id=doc.doc_id,
                tenant_id=_PUBLIC_USER.tenant_id,
                logical_document_id=doc.title or doc.doc_id,
                revision_id=doc.doc_id,
                parent_chunk_id=None,
                acl_groups=frozenset({"public"}),
                is_current=True,
                effective_from=None,
                effective_to=None,
                text=doc.text,
                parent_text=full_text,
                page_start=1,
                page_end=1,
                heading_path=(doc.title,) if doc.title else (),
                tokens=tokens,
                term_frequencies=tf,
            )
        )
    index.upsert(sparse_docs)
    return index


def _dot_top_k(
    query_vec: list[float],
    doc_ids: list[str],
    doc_vecs: list[list[float]],
    top_k: int,
) -> list[tuple[str, float]]:
    scored = [
        (doc_id, sum(a * b for a, b in zip(query_vec, vec, strict=False)))
        for doc_id, vec in zip(doc_ids, doc_vecs, strict=True)
    ]
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:top_k]


def _encode_matrix(embedder: EmbeddingProvider, texts: list[str]):
    vectors = embedder.embed_documents(texts)
    try:
        import numpy as np

        return np.asarray(vectors, dtype=np.float32)
    except ImportError:
        return vectors


def _batch_dense_topk(
    embedder: EmbeddingProvider,
    queries: list[str],
    doc_ids: list[str],
    doc_matrix,
    top_k: int,
) -> list[list[tuple[str, float]]]:
    q_vecs = [embedder.embed_query(q) for q in queries]
    try:
        import numpy as np

        if isinstance(doc_matrix, np.ndarray):
            q_mat = np.asarray(q_vecs, dtype=np.float32)
            scores = q_mat @ doc_matrix.T
            results: list[list[tuple[str, float]]] = []
            limit = min(top_k, len(doc_ids))
            for row in scores:
                if limit < len(doc_ids):
                    part = np.argpartition(-row, limit - 1)[:limit]
                    ordered = part[np.argsort(-row[part])]
                else:
                    ordered = np.argsort(-row)
                results.append([(doc_ids[int(i)], float(row[int(i)])) for i in ordered])
            return results
    except ImportError:
        pass
    return [_dot_top_k(qv, doc_ids, doc_matrix, top_k) for qv in q_vecs]


def evaluate_beir(
    dataset: BeirDataset,
    *,
    embedder: EmbeddingProvider,
    reranker: RerankerProvider,
    top_k: int = 10,
    rerank_candidates: int = 20,
) -> dict[str, object]:
    """Zero-shot BEIR retrieval ablation: BM25 vs Dense vs Hybrid RRF vs Hybrid+Rerank."""

    doc_map = {doc.doc_id: doc for doc in dataset.corpus}
    doc_ids = [doc.doc_id for doc in dataset.corpus]
    doc_texts = [f"{doc.title} {doc.text}".strip() for doc in dataset.corpus]

    t0 = time.perf_counter()
    bm25 = _build_bm25(dataset.corpus)
    doc_matrix = _encode_matrix(embedder, doc_texts)
    index_seconds = round(time.perf_counter() - t0, 2)

    query_ids = sorted(dataset.queries)
    query_texts = [dataset.queries[qid] for qid in query_ids]
    dense_all = _batch_dense_topk(embedder, query_texts, doc_ids, doc_matrix, rerank_candidates)

    from atlasops.access import build_retrieval_scope

    scope = build_retrieval_scope(_PUBLIC_USER, at=_PUBLIC_NOW)
    modes = ("bm25", "dense", "hybrid", "hybrid_rerank")
    recalls: dict[str, list[float]] = {m: [] for m in modes}
    ndcgs: dict[str, list[float]] = {m: [] for m in modes}
    mrrs: dict[str, list[float]] = {m: [] for m in modes}
    latencies: dict[str, list[float]] = {m: [] for m in modes}

    for qid, qtext, dense_pairs in zip(query_ids, query_texts, dense_all, strict=True):
        rel_map = dataset.qrels[qid]
        rel_set = set(rel_map)

        t_bm = time.perf_counter()
        bm_hits = bm25.search(scope, qtext, top_k=rerank_candidates, minimum_score=0.0)
        bm_ids = [h.chunk_id for h in bm_hits]
        latencies["bm25"].append((time.perf_counter() - t_bm) * 1000)

        dense_ids = [cid for cid, _ in dense_pairs]
        latencies["dense"].append(0.0)

        t_hy = time.perf_counter()
        hybrid_ids = _rrf_fuse(
            dense_ids,
            bm_ids,
            rrf_k=60,
            dense_weight=1.0,
            sparse_weight=1.0,
            limit=rerank_candidates,
        )
        latencies["hybrid"].append((time.perf_counter() - t_hy) * 1000)

        t_rr = time.perf_counter()
        cand_texts = [f"{doc_map[cid].title} {doc_map[cid].text}".strip() for cid in hybrid_ids]
        rr_scores = reranker.score(qtext, cand_texts) if cand_texts else []
        reranked_ids = [
            cid
            for cid, _ in sorted(
                zip(hybrid_ids, rr_scores, strict=True),
                key=lambda x: (-x[1], x[0]),
            )
        ]
        latencies["hybrid_rerank"].append((time.perf_counter() - t_rr) * 1000)

        for mode, ranked in (
            ("bm25", bm_ids),
            ("dense", dense_ids),
            ("hybrid", hybrid_ids),
            ("hybrid_rerank", reranked_ids),
        ):
            recalls[mode].append(_recall_at_k(ranked, rel_set, top_k))
            ndcgs[mode].append(_ndcg_at_k(ranked, rel_map, top_k))
            mrrs[mode].append(_mrr_at_k(ranked, rel_set, top_k))

    return {
        "dataset": f"BEIR/{dataset.name}",
        "corpus_size": len(dataset.corpus),
        "queries": len(query_ids),
        "top_k": top_k,
        "index_seconds": index_seconds,
        "modes": {
            mode: {
                "recall_at_k": asdict(bootstrap_ci(recalls[mode])),
                "ndcg_at_k": asdict(bootstrap_ci(ndcgs[mode])),
                "mrr_at_k": asdict(bootstrap_ci(mrrs[mode])),
                "rerank_or_search_p50_ms": round(percentile(latencies[mode], 0.50), 3),
            }
            for mode in modes
        },
    }


class _InMemoryPassageRetriever:
    """Adapter exposing HotpotQA example passages to MultiHopRetrievalService."""

    def __init__(
        self,
        passages: tuple[PublicDocument, ...],
        embedder: EmbeddingProvider,
        reranker: RerankerProvider,
        *,
        use_rerank: bool = True,
    ) -> None:
        self.passages = passages
        self.by_id = {p.doc_id: p for p in passages}
        self.doc_ids = [p.doc_id for p in passages]
        self.texts = [f"{p.title}\n{p.text}".strip() for p in passages]
        self.bm25 = _build_bm25(passages)
        self.doc_matrix = _encode_matrix(embedder, self.texts)
        self.embedder = embedder
        self.reranker = reranker
        self.use_rerank = use_rerank

    def search(
        self,
        context: UserContext,
        query: str,
        *,
        top_k: int = 5,
        at: datetime | None = None,
    ) -> RetrievalResult:
        from atlasops.access import build_retrieval_scope

        scope = build_retrieval_scope(context, at=at or _PUBLIC_NOW)
        bm_hits = self.bm25.search(scope, query, top_k=len(self.passages), minimum_score=0.0)
        bm_ids = [h.chunk_id for h in bm_hits]
        dense_pairs = _batch_dense_topk(
            self.embedder,
            [query],
            self.doc_ids,
            self.doc_matrix,
            len(self.passages),
        )[0]
        dense_ids = [cid for cid, _ in dense_pairs]
        fused = _rrf_fuse(dense_ids, bm_ids, limit=len(self.passages))
        if self.use_rerank and fused:
            scores = self.reranker.score(
                query,
                [f"{self.by_id[cid].title}\n{self.by_id[cid].text}" for cid in fused],
            )
            ranked = sorted(zip(fused, scores, strict=True), key=lambda x: (-x[1], x[0]))
        else:
            ranked = [(cid, 1.0 / (60 + i)) for i, cid in enumerate(fused, start=1)]

        hits = tuple(
            RetrievalCandidate(
                chunk_id=cid,
                parent_chunk_id=None,
                logical_document_id=self.by_id[cid].title,
                revision_id=self.by_id[cid].title,
                score=float(score),
                text=self.by_id[cid].text,
                parent_text=f"{self.by_id[cid].title}\n\n{self.by_id[cid].text}",
                page_start=1,
                page_end=1,
                heading_path=(self.by_id[cid].title,),
                retriever="reranked" if self.use_rerank else "hybrid",
            )
            for cid, score in ranked[:top_k]
        )
        return RetrievalResult(query=query, hits=hits, status="ok" if hits else "no_evidence")


def evaluate_hotpotqa(
    examples: tuple[HotpotExample, ...],
    *,
    embedder: EmbeddingProvider,
    reranker: RerankerProvider,
    top_k: int = 5,
) -> dict[str, object]:
    """Evaluate Hybrid+Rerank vs MultiHop on HotpotQA distractor multi-hop pairs."""

    metrics: dict[str, dict[str, list[float]]] = {
        mode: {"recall": [], "ndcg": [], "full_cov": [], "comp_cov": [], "bridge_cov": []}
        for mode in ("hybrid_rerank", "multihop")
    }
    decomposed_count = 0

    for ex in examples:
        gold = set(ex.supporting_titles)
        rel_map = {t: 1 for t in gold}
        base = _InMemoryPassageRetriever(ex.passages, embedder, reranker, use_rerank=True)
        mh = MultiHopRetrievalService(
            base,
            config=MultiHopRetrievalConfig(
                rrf_k=60,
                route_candidate_limit=5,
                max_per_logical_document=1,
                max_routes=4,
            ),
        )
        hr_res = base.search(_PUBLIC_USER, ex.question, top_k=top_k, at=_PUBLIC_NOW)
        mh_res = mh.search_with_trace(_PUBLIC_USER, ex.question, top_k=top_k, at=_PUBLIC_NOW)
        if len(mh_res.routes) > 1:
            decomposed_count += 1

        for mode, hits in (("hybrid_rerank", hr_res.hits), ("multihop", mh_res.hits)):
            titles = [h.logical_document_id for h in hits]
            rec = _recall_at_k(titles, gold, top_k)
            ndcg = _ndcg_at_k(titles, rel_map, top_k)
            full = 1.0 if gold.issubset(set(titles[:top_k])) else 0.0
            metrics[mode]["recall"].append(rec)
            metrics[mode]["ndcg"].append(ndcg)
            metrics[mode]["full_cov"].append(full)
            if ex.question_type == "comparison":
                metrics[mode]["comp_cov"].append(full)
            else:
                metrics[mode]["bridge_cov"].append(full)

    return {
        "dataset": "HotpotQA/distractor-validation",
        "questions": len(examples),
        "top_k": top_k,
        "decomposed_queries": decomposed_count,
        "comparison_questions": sum(1 for e in examples if e.question_type == "comparison"),
        "bridge_questions": sum(1 for e in examples if e.question_type != "comparison"),
        "modes": {
            mode: {
                "recall_at_k": asdict(bootstrap_ci(vals["recall"])),
                "ndcg_at_k": asdict(bootstrap_ci(vals["ndcg"])),
                "full_supporting_coverage": asdict(bootstrap_ci(vals["full_cov"])),
                "comparison_full_coverage": asdict(bootstrap_ci(vals["comp_cov"])),
                "bridge_full_coverage": asdict(bootstrap_ci(vals["bridge_cov"])),
            }
            for mode, vals in metrics.items()
        },
    }


def _token_f1(pred: str, gold: str) -> float:
    p_toks = _WORD_RE.findall(pred.lower())
    g_toks = _WORD_RE.findall(gold.lower())
    if not p_toks or not g_toks:
        return 0.0
    common = set(p_toks) & set(g_toks)
    if not common:
        return 0.0
    prec = len(common) / len(set(p_toks))
    rec = len(common) / len(set(g_toks))
    return 2 * prec * rec / (prec + rec)


def evaluate_canard(
    examples: tuple[CanardExample, ...],
    *,
    embedder: EmbeddingProvider,
    top_k: int = 5,
) -> dict[str, object]:
    """Evaluate ConversationQueryResolver on CANARD rewriting + passage retrieval."""

    resolver = ConversationQueryResolver()
    # Deduplicate contexts by page title to build a real retrieval pool.
    page_docs: dict[str, PublicDocument] = {}
    for ex in examples:
        if ex.true_page_title and ex.true_page_title not in page_docs:
            page_docs[ex.true_page_title] = PublicDocument(
                doc_id=ex.true_page_title,
                title=ex.true_page_title,
                text=ex.true_context,
            )
    corpus = tuple(page_docs.values())
    doc_ids = [d.doc_id for d in corpus]
    doc_matrix = _encode_matrix(embedder, [f"{d.title} {d.text}".strip() for d in corpus])

    triggered = 0
    orig_f1: list[float] = []
    res_f1: list[float] = []
    orig_queries: list[str] = []
    resolved_queries: list[str] = []
    gold_queries: list[str] = []

    for ex in examples:
        # Use topic title (History[0]) + prior questions for deterministic coreference.
        prior_context = [ex.history[0]] if ex.history else []
        res = resolver.resolve(ex.question, history=prior_context)
        if res.resolution != "unchanged":
            triggered += 1
        orig_f1.append(_token_f1(ex.question, ex.gold_rewrite))
        res_f1.append(_token_f1(res.resolved_query, ex.gold_rewrite))
        orig_queries.append(ex.question)
        resolved_queries.append(res.resolved_query)
        gold_queries.append(ex.gold_rewrite)

    orig_hits = _batch_dense_topk(embedder, orig_queries, doc_ids, doc_matrix, top_k)
    res_hits = _batch_dense_topk(embedder, resolved_queries, doc_ids, doc_matrix, top_k)
    gold_hits = _batch_dense_topk(embedder, gold_queries, doc_ids, doc_matrix, top_k)

    def _score_hits(all_hits) -> dict[str, dict[str, float]]:
        recs, mrrs = [], []
        for ex, pairs in zip(examples, all_hits, strict=True):
            ranked = [cid for cid, _ in pairs]
            gold = {ex.true_page_title}
            recs.append(_recall_at_k(ranked, gold, top_k))
            mrrs.append(_mrr_at_k(ranked, gold, top_k))
        return {
            "recall_at_k": asdict(bootstrap_ci(recs)),
            "mrr_at_k": asdict(bootstrap_ci(mrrs)),
        }

    return {
        "dataset": "CANARD/test",
        "turns": len(examples),
        "unique_pages": len(corpus),
        "top_k": top_k,
        "rewrite_trigger_rate": round(triggered / len(examples), 4) if examples else 0.0,
        "token_f1_vs_human_rewrite": {
            "original_question": asdict(bootstrap_ci(orig_f1)),
            "atlasops_resolved": asdict(bootstrap_ci(res_f1)),
        },
        "dense_retrieval_on_pool": {
            "original_question": _score_hits(orig_hits),
            "atlasops_resolved": _score_hits(res_hits),
            "human_gold_rewrite_upper_bound": _score_hits(gold_hits),
        },
    }


def evaluate_external_llm_citations(
    examples: tuple[HotpotExample, ...],
    *,
    embedder: EmbeddingProvider,
    reranker: RerankerProvider,
    generator: GenerationProvider,
    limit: int = 30,
    top_k: int = 5,
    input_price_per_1m_usd: float = 0.27,
    output_price_per_1m_usd: float = 1.10,
) -> dict[str, object]:
    """ALCE-style citation & answer grounding over external HotpotQA Wikipedia passages."""

    comp_target = max(1, limit // 2) if limit > 0 else 0
    comp = [e for e in examples if e.question_type == "comparison"][:comp_target]
    bridge = [e for e in examples if e.question_type != "comparison"][: limit - len(comp)]
    subset = tuple([*comp, *bridge])
    if len(subset) < min(limit, len(examples)):
        used = {e.example_id for e in subset}
        extra = [e for e in examples if e.example_id not in used][
            : limit - len(subset)
        ]
        subset = tuple([*subset, *extra])

    cite_pass = 0
    cite_prec: list[float] = []
    cite_rec: list[float] = []
    answer_match: list[float] = []
    ttfts: list[float] = []
    latencies: list[float] = []
    prompt_tokens = 0
    completion_tokens = 0
    errors: list[dict[str, str]] = []

    for ex in subset:
        base = _InMemoryPassageRetriever(ex.passages, embedder, reranker, use_rerank=True)
        mh = MultiHopRetrievalService(base)
        qa = GroundedQAService(mh, generator)
        t0 = time.perf_counter()
        try:
            ans = qa.answer(_PUBLIC_USER, ex.question, top_k=top_k)
        except Exception as err:
            latencies.append((time.perf_counter() - t0) * 1000)
            errors.append({"id": ex.example_id, "error": str(err)[:200]})
            cite_rec.append(0.0)
            answer_match.append(0.0)
            continue

        latencies.append((time.perf_counter() - t0) * 1000)
        if ans.ttft_ms is not None:
            ttfts.append(ans.ttft_ms)
        prompt_tokens += ans.usage.prompt_tokens
        completion_tokens += ans.usage.completion_tokens

        gold_titles = set(ex.supporting_titles)
        cited_titles = {c.logical_document_id for c in ans.citations}
        if ans.status == "answered":
            cite_pass += 1
            cite_prec.append(
                len(cited_titles & gold_titles) / len(cited_titles) if cited_titles else 0.0
            )
            cite_rec.append(
                len(cited_titles & gold_titles) / len(gold_titles) if gold_titles else 0.0
            )
            norm_gold = ex.answer.lower().strip()
            norm_ans = ans.answer.lower()
            matched = 1.0 if norm_gold and norm_gold in norm_ans else 0.0
            answer_match.append(matched)
        else:
            errors.append({"id": ex.example_id, "error": f"{ans.status}:{ans.validation_errors}"})
            cite_rec.append(0.0)
            answer_match.append(0.0)

    total_tokens = prompt_tokens + completion_tokens
    cost_usd = (
        prompt_tokens / 1_000_000 * input_price_per_1m_usd
        + completion_tokens / 1_000_000 * output_price_per_1m_usd
    )
    return {
        "dataset": "HotpotQA/ALCE-style-external-citations",
        "questions": len(subset),
        "model": getattr(generator, "model", type(generator).__name__),
        "citation_validation_pass_rate": round(cite_pass / len(subset), 4) if subset else 0.0,
        "citation_precision": asdict(bootstrap_ci(cite_prec)),
        "citation_recall": asdict(bootstrap_ci(cite_rec)),
        "gold_answer_contains_rate": asdict(bootstrap_ci(answer_match)),
        "ttft_p50_ms": round(percentile(ttfts, 0.50), 2) if ttfts else None,
        "e2e_p50_ms": round(percentile(latencies, 0.50), 2) if latencies else None,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "estimated_api_cost_usd": round(cost_usd, 6),
        "errors": errors,
    }


def _make_embedder(mode: str) -> EmbeddingProvider:
    if mode == "feature_hash":
        return FeatureHashEmbedder(dimension=256)
    provider = SentenceTransformerEmbeddingProvider(
        model_name="BAAI/bge-m3",
        device="cuda",
        batch_size=32,
    )
    if hasattr(provider.model, "max_seq_length"):
        provider.model.max_seq_length = 512
    if hasattr(provider.model, "half"):
        provider.model.half()
    return provider


def _make_reranker(mode: str) -> RerankerProvider:
    if mode == "feature_hash":
        return LexicalCrossEncoderReranker()
    reranker = SentenceTransformersCrossEncoderReranker(
        model_name="BAAI/bge-reranker-base",
        device="cuda",
        batch_size=32,
        max_length=512,
    )
    inner = getattr(reranker.model, "model", None)
    if inner is not None and hasattr(inner, "half"):
        inner.half()
    return reranker


def _make_generator(mode: str) -> GenerationProvider:
    if mode == "extractive":
        return ExtractiveGenerationProvider()
    provider = generation_provider_from_environment()
    if not isinstance(provider, OpenAICompatibleGenerationProvider):
        raise ValueError("ATLASOPS_GENERATION_MODE must be openai_compatible")
    return provider


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AtlasOps public external benchmarks.")
    parser.add_argument(
        "--task",
        choices=("all", "beir", "hotpotqa", "canard", "external_llm"),
        default="all",
    )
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
    parser.add_argument("--hotpot-limit", type=int, default=300)
    parser.add_argument("--canard-limit", type=int, default=300)
    parser.add_argument("--llm-limit", type=int, default=30)
    parser.add_argument("--proxy", type=str, default=None)
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    load_project_dotenv(force=True)
    root = args.root or default_benchmarks_root()
    embedder = _make_embedder(args.embedding_mode)
    reranker = _make_reranker(args.embedding_mode)
    report: dict[str, object] = {
        "embedding_mode": args.embedding_mode,
        "generation_mode": args.generation_mode,
    }

    if args.task in ("all", "beir"):
        beir_results = {}
        for name in ("scifact", "nfcorpus"):
            print(f"[bench] running BEIR/{name}...", flush=True)
            ds_dir = download_beir_dataset(name, root=root, proxy_url=args.proxy)
            beir_results[name] = evaluate_beir(
                load_beir_dataset(ds_dir, name=name),
                embedder=embedder,
                reranker=reranker,
            )
            print(
                f"[bench] done BEIR/{name}: "
                f"nDCG@10={beir_results[name]['modes']['hybrid_rerank']['ndcg_at_k']['mean']}",
                flush=True,
            )
        report["beir"] = beir_results

    hotpot_examples: tuple[HotpotExample, ...] | None = None
    if args.task in ("all", "hotpotqa", "external_llm"):
        hp_path = download_hotpotqa_validation(
            limit=args.hotpot_limit,
            root=root,
            proxy_url=args.proxy,
        )
        hotpot_examples = load_hotpotqa_dataset(hp_path)
    if args.task in ("all", "hotpotqa") and hotpot_examples is not None:
        print(f"[bench] running HotpotQA ({len(hotpot_examples)})...", flush=True)
        report["hotpotqa"] = evaluate_hotpotqa(
            hotpot_examples,
            embedder=embedder,
            reranker=reranker,
        )
        print(
            "[bench] done HotpotQA: "
            f"full_cov={report['hotpotqa']['modes']['multihop']['full_supporting_coverage']['mean']}",
            flush=True,
        )

    if args.task in ("all", "canard"):
        canard_path = download_canard_test(
            limit=args.canard_limit,
            root=root,
            proxy_url=args.proxy,
        )
        canard_examples = load_canard_dataset(canard_path)
        print(f"[bench] running CANARD ({len(canard_examples)})...", flush=True)
        report["canard"] = evaluate_canard(
            canard_examples,
            embedder=embedder,
        )
        print(
            "[bench] done CANARD: "
            f"trigger={report['canard']['rewrite_trigger_rate']}",
            flush=True,
        )

    if args.task in ("all", "external_llm") and hotpot_examples is not None:
        print(f"[bench] running External LLM citations ({args.llm_limit})...", flush=True)
        generator = _make_generator(args.generation_mode)
        report["external_llm_citations"] = evaluate_external_llm_citations(
            hotpot_examples,
            embedder=embedder,
            reranker=reranker,
            generator=generator,
            limit=args.llm_limit,
        )
        print(
            "[bench] done External LLM citations: "
            f"pass={report['external_llm_citations']['citation_validation_pass_rate']}",
            flush=True,
        )

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
