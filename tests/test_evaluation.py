from __future__ import annotations

import math

from atlasops.evaluation import (
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
    run_seed_evaluation,
)


def test_retrieval_metric_formulas() -> None:
    retrieved = ["rev-b", "rev-a"]
    expected = ["rev-a", "rev-b"]

    assert recall_at_k(retrieved, expected) == 1.0
    assert ndcg_at_k(retrieved, expected) == 1.0
    assert reciprocal_rank(retrieved, expected) == 1.0
    assert reciprocal_rank(["rev-c", "rev-a"], ["rev-a"]) == 0.5
    assert recall_at_k(["rev-c"], expected) == 0.0
    assert ndcg_at_k(["rev-c"], expected) == 0.0
    assert reciprocal_rank(["rev-c"], expected) == 0.0


def test_ndcg_penalizes_gold_evidence_at_lower_rank() -> None:
    expected = ["rev-a", "rev-b"]
    ideal = ndcg_at_k(["rev-a", "rev-b"], expected)
    partial = ndcg_at_k(["rev-c", "rev-a", "rev-b"], expected)

    assert math.isclose(ideal, 1.0)
    assert 0.0 < partial < ideal


def test_seed_evaluation_runs_all_thirty_questions() -> None:
    report = run_seed_evaluation(top_k=5)

    assert len(report.results) == 100
    assert report.metrics.questions == 100
    assert report.metrics.answerable_questions == 76
    assert report.metrics.unanswerable_questions == 24
    assert report.metrics.forbidden_leak_count == 0
    assert 0.0 <= report.metrics.retrieval_recall_at_k <= 1.0
    assert 0.0 <= report.metrics.retrieval_ndcg_at_k <= 1.0
    assert 0.0 <= report.metrics.no_answer_refusal_rate <= 1.0
    assert 0.0 <= report.metrics.permission_refusal_rate <= 1.0

