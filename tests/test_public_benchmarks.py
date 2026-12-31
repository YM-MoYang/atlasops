from __future__ import annotations

import json
from pathlib import Path

from atlasops.embedding import FeatureHashEmbedder
from atlasops.generation import ExtractiveGenerationProvider
from atlasops.public_benchmark_loaders import (
    load_beir_dataset,
    load_canard_dataset,
    load_hotpotqa_dataset,
)
from atlasops.public_benchmarks import (
    bootstrap_ci,
    evaluate_beir,
    evaluate_canard,
    evaluate_external_llm_citations,
    evaluate_hotpotqa,
)
from atlasops.reranking import LexicalCrossEncoderReranker


def test_bootstrap_ci_bounds_are_ordered() -> None:
    ci = bootstrap_ci([0.2, 0.5, 0.8, 1.0, 0.9], resamples=200, seed=7)
    assert 0.0 <= ci.ci95_low <= ci.mean <= ci.ci95_high <= 1.0


def test_beir_loader_and_evaluator_work_offline(tmp_path: Path) -> None:
    ds_dir = tmp_path / "mini_beir"
    (ds_dir / "qrels").mkdir(parents=True)
    (ds_dir / "corpus.jsonl").write_text(
        json.dumps({"_id": "d1", "title": "Solar", "text": "Solar panels convert sunlight."})
        + "\n"
        + json.dumps({"_id": "d2", "title": "Wind", "text": "Wind turbines spin rotors."})
        + "\n",
        encoding="utf-8",
    )
    (ds_dir / "queries.jsonl").write_text(
        json.dumps({"_id": "q1", "text": "How do solar panels work?"}) + "\n",
        encoding="utf-8",
    )
    (ds_dir / "qrels" / "test.tsv").write_text(
        "query-id\tcorpus-id\tscore\nq1\td1\t1\n",
        encoding="utf-8",
    )

    dataset = load_beir_dataset(ds_dir, name="mini")
    report = evaluate_beir(
        dataset,
        embedder=FeatureHashEmbedder(dimension=64),
        reranker=LexicalCrossEncoderReranker(),
        top_k=2,
        rerank_candidates=2,
    )

    assert report["dataset"] == "BEIR/mini"
    assert report["queries"] == 1
    assert report["modes"]["hybrid_rerank"]["recall_at_k"]["mean"] == 1.0


def test_hotpotqa_and_external_llm_citation_evaluator_work_offline(
    tmp_path: Path,
) -> None:
    hp_file = tmp_path / "hotpot.jsonl"
    row = {
        "id": "hp1",
        "question": "Compare Alpha City and Beta Town populations.",
        "answer": "Alpha City",
        "type": "comparison",
        "level": "medium",
        "supporting_facts": {"title": ["Alpha City", "Beta Town"], "sent_id": [0, 0]},
        "context": {
            "title": ["Alpha City", "Beta Town", "Gamma Lake"],
            "sentences": [
                ["Alpha City has a population of 500,000 residents."],
                ["Beta Town has a population of 12,000 residents."],
                ["Gamma Lake is a freshwater lake in the mountains."],
            ],
        },
    }
    hp_file.write_text(json.dumps(row) + "\n", encoding="utf-8")

    examples = load_hotpotqa_dataset(hp_file)
    embedder = FeatureHashEmbedder(dimension=64)
    reranker = LexicalCrossEncoderReranker()

    mh_report = evaluate_hotpotqa(
        examples,
        embedder=embedder,
        reranker=reranker,
        top_k=2,
    )
    assert mh_report["questions"] == 1
    assert mh_report["decomposed_queries"] == 1
    assert mh_report["modes"]["multihop"]["full_supporting_coverage"]["mean"] == 1.0

    llm_report = evaluate_external_llm_citations(
        examples,
        embedder=embedder,
        reranker=reranker,
        generator=ExtractiveGenerationProvider(),
        limit=1,
        top_k=2,
    )
    assert llm_report["questions"] == 1
    assert llm_report["citation_validation_pass_rate"] == 1.0


def test_canard_loader_and_evaluator_work_offline(tmp_path: Path) -> None:
    canard_file = tmp_path / "canard.jsonl"
    rows = [
        {
            "QuAC_dialog_id": "d1",
            "Question_no": 1,
            "History": ["Apollo 11", "Moon landing"],
            "Question": "When did it launch?",
            "Rewrite": "When did Apollo 11 launch?",
            "true_page_title": "Apollo 11",
            "true_contexts": "Apollo 11 launched on July 16, 1969.",
        },
        {
            "QuAC_dialog_id": "d2",
            "Question_no": 1,
            "History": ["Voyager 1", "Space probe"],
            "Question": "Where is it now?",
            "Rewrite": "Where is Voyager 1 now?",
            "true_page_title": "Voyager 1",
            "true_contexts": "Voyager 1 entered interstellar space in 2012.",
        },
    ]
    canard_file.write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n",
        encoding="utf-8",
    )

    examples = load_canard_dataset(canard_file)
    report = evaluate_canard(
        examples,
        embedder=FeatureHashEmbedder(dimension=64),
        top_k=2,
    )

    assert report["turns"] == 2
    assert report["rewrite_trigger_rate"] == 1.0
    assert (
        report["token_f1_vs_human_rewrite"]["atlasops_resolved"]["mean"]
        > report["token_f1_vs_human_rewrite"]["original_question"]["mean"]
    )
