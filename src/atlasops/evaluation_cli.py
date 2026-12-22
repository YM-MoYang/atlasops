"""Command-line entry point for AtlasOps evaluation."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from atlasops.embedding import (
    EmbeddingProvider,
    FeatureHashEmbedder,
    SentenceTransformerEmbeddingProvider,
)
from atlasops.evaluation import run_seed_evaluation
from atlasops.generation import (
    ExtractiveGenerationProvider,
    GenerationProvider,
    generation_provider_from_environment,
)
from atlasops.model_profiles import profile_for_embedding_mode
from atlasops.multihop import MultiHopRetrievalConfig
from atlasops.reranking import (
    LexicalCrossEncoderReranker,
    RerankerProvider,
    SentenceTransformersCrossEncoderReranker,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the AtlasOps seed retrieval and QA evaluation.",
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--min-score", type=float, default=None)
    parser.add_argument("--sparse-min-score", type=float, default=None)
    parser.add_argument("--rerank-min-score", type=float, default=None)
    parser.add_argument("--hybrid-rrf-k", type=int, default=None)
    parser.add_argument("--hybrid-dense-weight", type=float, default=None)
    parser.add_argument("--hybrid-sparse-weight", type=float, default=None)
    parser.add_argument("--multihop-rrf-k", type=int, default=60)
    parser.add_argument("--multihop-route-limit", type=int, default=5)
    parser.add_argument("--multihop-max-per-document", type=int, default=1)
    parser.add_argument("--multihop-max-routes", type=int, default=4)
    parser.add_argument(
        "--embedding-mode",
        choices=("feature_hash", "sentence_transformers"),
        default="feature_hash",
    )
    parser.add_argument("--embedding-model", default=None)
    parser.add_argument("--embedding-device", default=None)
    parser.add_argument(
        "--reranker-mode",
        choices=("lexical", "sentence_transformers"),
        default=None,
    )
    parser.add_argument("--reranker-model", default=None)
    parser.add_argument("--reranker-device", default=None)
    parser.add_argument(
        "--retriever",
        choices=("dense", "sparse", "hybrid", "hybrid_rerank", "multihop"),
        default="dense",
    )
    parser.add_argument(
        "--split",
        choices=("all", "dev", "test"),
        default="all",
    )
    parser.add_argument(
        "--generator",
        choices=("extractive", "environment"),
        default="extractive",
    )
    arguments = parser.parse_args()
    profile = profile_for_embedding_mode(arguments.embedding_mode)
    embedding_model = (
        arguments.embedding_model
        or profile.embedding_model
        or "BAAI/bge-m3"
    )
    reranker_mode = arguments.reranker_mode or profile.reranker_mode
    reranker_model = (
        arguments.reranker_model
        or profile.reranker_model
        or (
            "BAAI/bge-reranker-base"
            if reranker_mode == "sentence_transformers"
            else None
        )
    )
    generator: GenerationProvider = (
        generation_provider_from_environment()
        if arguments.generator == "environment"
        else ExtractiveGenerationProvider()
    )
    embedder: EmbeddingProvider = (
        SentenceTransformerEmbeddingProvider(
            embedding_model,
            device=arguments.embedding_device,
        )
        if arguments.embedding_mode == "sentence_transformers"
        else FeatureHashEmbedder(dimension=128)
    )
    if reranker_mode == "sentence_transformers":
        reranker: RerankerProvider = SentenceTransformersCrossEncoderReranker(
            reranker_model,
            device=arguments.reranker_device,
        )
    else:
        reranker = LexicalCrossEncoderReranker()
    report = run_seed_evaluation(
        top_k=arguments.top_k,
        generator=generator,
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
        retriever_mode=arguments.retriever,
        split=arguments.split,
        hybrid_rrf_k=(
            arguments.hybrid_rrf_k
            if arguments.hybrid_rrf_k is not None
            else profile.rrf_k
        ),
        hybrid_dense_weight=(
            arguments.hybrid_dense_weight
            if arguments.hybrid_dense_weight is not None
            else profile.dense_weight
        ),
        hybrid_sparse_weight=(
            arguments.hybrid_sparse_weight
            if arguments.hybrid_sparse_weight is not None
            else profile.sparse_weight
        ),
        multihop_config=MultiHopRetrievalConfig(
            rrf_k=arguments.multihop_rrf_k,
            route_candidate_limit=arguments.multihop_route_limit,
            max_per_logical_document=arguments.multihop_max_per_document,
            max_routes=arguments.multihop_max_routes,
        ),
    )
    print(
        json.dumps(
            asdict(report),
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    main()

