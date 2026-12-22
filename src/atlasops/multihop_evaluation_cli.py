"""Command-line entry point for the supplemental multi-hop evaluation suite."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from atlasops.embedding import (
    FeatureHashEmbedder,
    SentenceTransformerEmbeddingProvider,
)
from atlasops.hybrid import HybridRetrievalConfig
from atlasops.model_profiles import profile_for_embedding_mode
from atlasops.multihop import MultiHopRetrievalConfig
from atlasops.multihop_evaluation import (
    run_multihop_evaluation,
)
from atlasops.reranking import (
    LexicalCrossEncoderReranker,
    SentenceTransformersCrossEncoderReranker,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the 20-question multi-hop evaluation suite.",
    )
    parser.add_argument(
        "--retriever",
        choices=(
            "hybrid_rerank",
            "multihop",
            "conversation_multihop",
            "all",
        ),
        default="conversation_multihop",
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--embedding-mode",
        choices=("feature_hash", "sentence_transformers"),
        default="feature_hash",
    )
    parser.add_argument("--embedding-device", default=None)
    parser.add_argument(
        "--reranker-mode",
        choices=("lexical", "sentence_transformers"),
        default=None,
    )
    parser.add_argument("--reranker-device", default=None)
    parser.add_argument("--min-score", type=float, default=None)
    parser.add_argument("--sparse-min-score", type=float, default=None)
    parser.add_argument("--rerank-min-score", type=float, default=None)
    arguments = parser.parse_args()

    profile = profile_for_embedding_mode(arguments.embedding_mode)
    embedder = (
        SentenceTransformerEmbeddingProvider(
            profile.embedding_model or "BAAI/bge-m3",
            device=arguments.embedding_device,
        )
        if arguments.embedding_mode == "sentence_transformers"
        else FeatureHashEmbedder(dimension=128)
    )
    reranker_mode = arguments.reranker_mode or profile.reranker_mode
    reranker = (
        SentenceTransformersCrossEncoderReranker(
            profile.reranker_model or "BAAI/bge-reranker-base",
            device=arguments.reranker_device,
        )
        if reranker_mode == "sentence_transformers"
        else LexicalCrossEncoderReranker()
    )
    modes = (
        ("hybrid_rerank", "multihop", "conversation_multihop")
        if arguments.retriever == "all"
        else (arguments.retriever,)
    )
    reports = {}
    for retriever_mode in modes:
        reports[retriever_mode] = asdict(
            run_multihop_evaluation(
                retriever_mode=retriever_mode,
                top_k=arguments.top_k,
                embedder=embedder,
                reranker=reranker,
                min_score=(
                    arguments.min_score
                    if arguments.min_score is not None
                    else profile.dense_min_score
                ),
                sparse_min_score=(
                    arguments.sparse_min_score
                    if arguments.sparse_min_score is not None
                    else profile.sparse_min_score
                ),
                rerank_min_score=(
                    arguments.rerank_min_score
                    if arguments.rerank_min_score is not None
                    else profile.rerank_min_score
                ),
                hybrid_config=HybridRetrievalConfig(
                    rrf_k=profile.rrf_k,
                    dense_weight=profile.dense_weight,
                    sparse_weight=profile.sparse_weight,
                ),
                multihop_config=MultiHopRetrievalConfig(),
            )
        )
    output = (
        reports
        if len(modes) > 1
        else reports[modes[0]]
    )
    print(
        json.dumps(
            output,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
