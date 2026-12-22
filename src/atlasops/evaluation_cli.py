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
    parser.add_argument("--min-score", type=float, default=0.25)
    parser.add_argument("--sparse-min-score", type=float, default=3.0)
    parser.add_argument("--rerank-min-score", type=float, default=0.05)
    parser.add_argument(
        "--embedding-mode",
        choices=("feature_hash", "sentence_transformers"),
        default="feature_hash",
    )
    parser.add_argument("--embedding-model", default="BAAI/bge-m3")
    parser.add_argument("--embedding-device", default=None)
    parser.add_argument(
        "--reranker-mode",
        choices=("lexical", "sentence_transformers"),
        default="lexical",
    )
    parser.add_argument("--reranker-model", default="BAAI/bge-reranker-base")
    parser.add_argument("--reranker-device", default=None)
    parser.add_argument(
        "--retriever",
        choices=("dense", "sparse", "hybrid", "hybrid_rerank"),
        default="dense",
    )
    parser.add_argument(
        "--generator",
        choices=("extractive", "environment"),
        default="extractive",
    )
    arguments = parser.parse_args()
    generator: GenerationProvider = (
        generation_provider_from_environment()
        if arguments.generator == "environment"
        else ExtractiveGenerationProvider()
    )
    embedder: EmbeddingProvider = (
        SentenceTransformerEmbeddingProvider(
            arguments.embedding_model,
            device=arguments.embedding_device,
        )
        if arguments.embedding_mode == "sentence_transformers"
        else FeatureHashEmbedder(dimension=128)
    )
    reranker: RerankerProvider = (
        SentenceTransformersCrossEncoderReranker(
            arguments.reranker_model,
            device=arguments.reranker_device,
        )
        if arguments.reranker_mode == "sentence_transformers"
        else LexicalCrossEncoderReranker()
    )
    report = run_seed_evaluation(
        top_k=arguments.top_k,
        generator=generator,
        embedder=embedder,
        reranker=reranker,
        min_score=arguments.min_score,
        sparse_min_score=arguments.sparse_min_score,
        rerank_min_score=arguments.rerank_min_score,
        retriever_mode=arguments.retriever,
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

