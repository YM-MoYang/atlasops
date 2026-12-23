from __future__ import annotations

from collections import Counter

from atlasops.final_evaluation import (
    load_final_questions,
    run_final_evaluation,
)
from atlasops.seed import load_seed_pack


def test_final_suite_contains_one_hundred_fifty_unique_questions() -> None:
    seed = load_seed_pack()
    questions = load_final_questions(seed)

    assert len(questions) == 150
    assert len({item.question.question_id for item in questions}) == 150
    assert Counter(item.suite for item in questions) == {
        "core": 100,
        "multihop": 20,
        "extension": 30,
    }


def test_final_evaluation_reports_metrics_cost_and_error_analysis() -> None:
    report = run_final_evaluation(
        retriever_mode="conversation_multihop",
        embedding_dimension=128,
        gpu_hourly_rate_usd=0.40,
    )

    assert report.metrics.questions == 150
    assert report.metrics.answerable_questions == 119
    assert report.metrics.unanswerable_questions == 31
    assert report.metrics.forbidden_leak_count == 0
    assert report.metrics.stale_leak_count == 0
    assert 0.0 <= report.metrics.retrieval_recall_at_k <= 1.0
    assert report.metrics.p50_latency_ms >= 0
    assert report.metrics.p95_latency_ms >= report.metrics.p50_latency_ms
    assert report.cost.external_api_calls == 0
    assert report.cost.external_api_cost_usd == 0.0
    assert report.cost.gpu_hourly_rate_usd == 0.40
    assert report.cost.local_retrieval_calls >= 150
    assert report.cost.estimated_gpu_cost_usd >= 0.0
    assert {item.scope for item in report.slices} == {"suite", "category"}
    assert {item.key for item in report.slices if item.scope == "suite"} == {
        "core",
        "multihop",
        "extension",
    }
    assert sum(report.error_summary.values()) == len(report.errors)
