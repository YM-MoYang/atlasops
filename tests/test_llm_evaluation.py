from __future__ import annotations

from atlasops.final_dataset import load_final_questions
from atlasops.llm_evaluation import (
    key_fact_overlap,
    run_llm_evaluation,
    select_stratified_sample,
)
from atlasops.seed import load_seed_pack


def test_stratified_sample_covers_all_categories() -> None:
    questions = load_final_questions(load_seed_pack())
    sample = select_stratified_sample(questions, sample_size=36)

    assert len(sample) == 36
    categories = {item.question.category.value for item in sample}
    assert categories == {
        "single_hop",
        "multi_hop",
        "table",
        "version",
        "no_answer",
        "permission",
    }
    assert len({item.question.question_id for item in sample}) == 36


def test_key_fact_overlap_scores_numbers_and_keywords() -> None:
    overlap = key_fact_overlap(
        "35 days encrypted at rest",
        "Retained for 35 days, encrypted at rest.",
    )
    assert overlap == 1.0
    assert key_fact_overlap("P1 priority", "Unrelated text") == 0.0


def test_llm_evaluation_offline_extractive_baseline() -> None:
    report = run_llm_evaluation(
        sample_size=12,
        embedding_mode="feature_hash",
        generation_mode="extractive",
    )

    assert report.sample_size == 12
    assert report.metrics.questions == 12
    assert report.metrics.forbidden_leak_count == 0
    assert report.metrics.stale_leak_count == 0
    assert report.metrics.citation_validation_pass_rate == 1.0
    assert report.cost.estimated_api_cost_usd == 0.0
    assert report.to_dict()["sample_size"] == 12
