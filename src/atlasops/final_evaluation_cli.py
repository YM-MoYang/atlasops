"""Command-line entry point for the 150-question final evaluation."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from atlasops.embedding import (
    FeatureHashEmbedder,
    SentenceTransformerEmbeddingProvider,
)
from atlasops.final_evaluation import run_final_evaluation
from atlasops.hybrid import HybridRetrievalConfig
from atlasops.model_profiles import profile_for_embedding_mode
from atlasops.multihop import MultiHopRetrievalConfig
from atlasops.reranking import (
    LexicalCrossEncoderReranker,
    SentenceTransformersCrossEncoderReranker,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the final 150-question AtlasOps evaluation.",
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
    parser.add_argument("--gpu-hourly-rate-usd", type=float, default=0.0)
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
            run_final_evaluation(
                retriever_mode=retriever_mode,
                top_k=arguments.top_k,
                embedder=embedder,
                reranker=reranker,
                min_score=profile.dense_min_score,
                sparse_min_score=profile.sparse_min_score,
                rerank_min_score=profile.rerank_min_score,
                hybrid_config=HybridRetrievalConfig(
                    rrf_k=profile.rrf_k,
                    dense_weight=profile.dense_weight,
                    sparse_weight=profile.sparse_weight,
                ),
                multihop_config=MultiHopRetrievalConfig(),
                gpu_hourly_rate_usd=arguments.gpu_hourly_rate_usd,
            )
        )
    output = reports if len(modes) > 1 else reports[modes[0]]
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
