from __future__ import annotations

from collections import Counter
from pathlib import Path

from atlasops.evaluation_split import split_seed_questions
from atlasops.seed import load_seed_pack

SEED_ROOT = Path(__file__).resolve().parents[1] / "data" / "seed"


def test_split_is_deterministic_disjoint_and_stratified() -> None:
    questions = tuple(load_seed_pack(SEED_ROOT).questions)
    dev = split_seed_questions(questions, split="dev")
    test = split_seed_questions(questions, split="test")

    assert len(dev) == 69
    assert len(test) == 31
    assert not {item.question_id for item in dev}.intersection(
        item.question_id for item in test
    )
    assert Counter(item.category for item in dev).keys() == Counter(
        item.category for item in test
    ).keys()
    assert split_seed_questions(questions, split="test") == test


def test_all_split_returns_everything() -> None:
    questions = tuple(load_seed_pack(SEED_ROOT).questions)

    assert split_seed_questions(questions, split="all") == questions

