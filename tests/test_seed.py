from pathlib import Path

from atlasops.access import evaluate_document_access
from atlasops.seed import QuestionCategory, load_seed_pack

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_seed_pack_has_expected_scale() -> None:
    seed = load_seed_pack(PROJECT_ROOT / "data" / "seed")

    assert len(seed.tenants) == 2
    assert len(seed.users) == 6
    assert len(seed.documents) == 10
    assert len(seed.questions) == 30


def test_seed_pack_covers_required_question_categories() -> None:
    seed = load_seed_pack(PROJECT_ROOT / "data" / "seed")
    categories = {question.category for question in seed.questions}

    assert categories == set(QuestionCategory)


def test_every_logical_document_has_one_current_revision() -> None:
    seed = load_seed_pack(PROJECT_ROOT / "data" / "seed")

    for document in seed.documents:
        current_same_document = [
            candidate
            for candidate in seed.documents
            if candidate.tenant_id == document.tenant_id
            and candidate.logical_document_id == document.logical_document_id
            and candidate.is_current
        ]
        assert len(current_same_document) == 1


def test_permission_questions_have_inaccessible_forbidden_evidence() -> None:
    seed = load_seed_pack(PROJECT_ROOT / "data" / "seed")
    permission_questions = [
        question
        for question in seed.questions
        if question.category is QuestionCategory.PERMISSION
    ]

    assert permission_questions
    for question in permission_questions:
        user = seed.user_by_id(question.user_id)
        assert question.forbidden_evidence
        for revision_id in question.forbidden_evidence:
            document = seed.document_by_revision(revision_id)
            decision = evaluate_document_access(
                user.to_context(),
                document.to_access_scope(),
            )
            assert decision.allowed is False


def test_no_answer_questions_do_not_include_gold_evidence() -> None:
    seed = load_seed_pack(PROJECT_ROOT / "data" / "seed")

    no_answer_questions = [
        question
        for question in seed.questions
        if question.category is QuestionCategory.NO_ANSWER
    ]
    assert no_answer_questions
    assert all(not question.expected_evidence for question in no_answer_questions)


def test_multi_hop_questions_require_multiple_documents() -> None:
    seed = load_seed_pack(PROJECT_ROOT / "data" / "seed")

    multi_hop_questions = [
        question
        for question in seed.questions
        if question.category is QuestionCategory.MULTI_HOP
    ]

    assert multi_hop_questions
    assert all(
        len(question.expected_evidence) >= 2 for question in multi_hop_questions
    )

