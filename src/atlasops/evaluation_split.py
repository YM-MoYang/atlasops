"""Deterministic stratified Dev/Test split for the seed evaluation set."""

from __future__ import annotations

import math
from collections import defaultdict
from hashlib import sha256

from atlasops.seed import EvalQuestion


def split_seed_questions(
    questions: tuple[EvalQuestion, ...],
    *,
    split: str = "all",
    test_fraction: float = 0.3,
) -> tuple[EvalQuestion, ...]:
    if split == "all":
        return questions
    if split not in {"dev", "test"}:
        raise ValueError(f"unsupported split: {split}")
    if not 0.0 < test_fraction < 1.0:
        raise ValueError("test_fraction must be between 0 and 1")

    by_category: dict[str, list[EvalQuestion]] = defaultdict(list)
    for question in questions:
        by_category[question.category.value].append(question)

    test_ids: set[str] = set()
    for category_questions in by_category.values():
        ordered = sorted(
            category_questions,
            key=lambda question: sha256(
                question.question_id.encode("utf-8")
            ).hexdigest(),
        )
        test_count = int(math.floor(len(ordered) * test_fraction + 0.5))
        test_count = min(max(test_count, 1), max(len(ordered) - 1, 0))
        test_ids.update(
            question.question_id for question in ordered[:test_count]
        )

    selected_ids = test_ids if split == "test" else {
        question.question_id
        for question in questions
        if question.question_id not in test_ids
    }
    return tuple(
        question
        for question in questions
        if question.question_id in selected_ids
    )

