from __future__ import annotations

from pathlib import Path

from atlasops.multihop_evaluation import (
    load_multihop_questions,
    run_multihop_evaluation,
)
from atlasops.seed import load_seed_pack

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_supplemental_multihop_set_has_twenty_valid_questions() -> None:
    seed = load_seed_pack(PROJECT_ROOT / "data" / "seed")
    questions = load_multihop_questions(seed)

    assert len(questions) == 20
    assert sum(bool(question.history) for question in questions) == 6
    assert sum(bool(question.stale_evidence) for question in questions) == 6
    assert all(len(question.expected_evidence) >= 2 for question in questions)
    assert {question.category.value for question in questions} == {
        "multi_hop",
        "version",
    }
    assert len({question.question_id for question in questions}) == 20


def test_multihop_evaluation_is_repeatable_and_conflict_safe() -> None:
    first = run_multihop_evaluation(
        retriever_mode="conversation_multihop",
        embedding_dimension=128,
    )
    second = run_multihop_evaluation(
        retriever_mode="conversation_multihop",
        embedding_dimension=128,
    )

    assert first.metrics.questions == 20
    assert first.metrics.conversation_questions == 6
    assert first.metrics.conflict_questions == 6
    assert first.metrics.reference_resolution_rate == 1.0
    assert first.metrics.stale_leak_count == 0
    assert first.metrics.retrieval_recall_at_k > 0.5
    assert first.metrics.full_evidence_coverage_rate > 0.25
    assert [
        result.retrieved_revision_ids for result in first.results
    ] == [
        result.retrieved_revision_ids for result in second.results
    ]
