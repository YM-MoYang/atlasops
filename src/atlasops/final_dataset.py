"""Loading and validation for the 150-question final evaluation set."""

from __future__ import annotations

from atlasops.final_models import FinalQuestion
from atlasops.seed import SeedPack, load_supplemental_questions


def load_final_questions(seed: SeedPack) -> tuple[FinalQuestion, ...]:
    core = tuple(
        FinalQuestion(suite="core", question=question)
        for question in seed.questions
    )
    multihop_questions = load_supplemental_questions(
        seed,
        "multihop_questions.jsonl",
    )
    multihop = tuple(
        FinalQuestion(suite="multihop", question=question)
        for question in multihop_questions
    )
    extension_questions = load_supplemental_questions(
        seed,
        "extension_questions.jsonl",
        existing_ids={
            question.question_id for question in multihop_questions
        },
    )
    extension = tuple(
        FinalQuestion(suite="extension", question=question)
        for question in extension_questions
    )
    final = (*core, *multihop, *extension)
    if len({item.question.question_id for item in final}) != len(final):
        raise ValueError("final evaluation question IDs must be unique")
    return final
