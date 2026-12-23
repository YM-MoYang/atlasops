"""Loading and validation for the local seed corpus and evaluation set."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from atlasops.access import (
    DocumentAccessScope,
    UserContext,
    UserRole,
    evaluate_document_access,
)


class QuestionCategory(StrEnum):
    SINGLE_HOP = "single_hop"
    MULTI_HOP = "multi_hop"
    TABLE = "table"
    VERSION = "version"
    NO_ANSWER = "no_answer"
    PERMISSION = "permission"


class TenantSeed(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    groups: frozenset[str] = Field(min_length=1)


class UserSeed(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    groups: frozenset[str] = Field(default_factory=frozenset)
    role: UserRole = UserRole.EMPLOYEE

    def to_context(self) -> UserContext:
        return UserContext(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            groups=self.groups,
            role=self.role,
        )


class DocumentSeed(BaseModel):
    model_config = ConfigDict(frozen=True)

    logical_document_id: str = Field(min_length=1)
    revision_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    source_path: str = Field(min_length=1)
    acl_groups: frozenset[str] = Field(min_length=1)
    is_current: bool = True
    effective_from: datetime | None = None
    effective_to: datetime | None = None

    @field_validator("source_path")
    @classmethod
    def source_path_must_be_relative(cls, value: str) -> str:
        path = Path(value)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("source_path must stay inside the seed directory")
        return path.as_posix()

    def to_access_scope(self) -> DocumentAccessScope:
        return DocumentAccessScope(
            tenant_id=self.tenant_id,
            acl_groups=self.acl_groups,
            is_current=self.is_current,
            effective_from=self.effective_from,
            effective_to=self.effective_to,
        )


class EvalQuestion(BaseModel):
    model_config = ConfigDict(frozen=True)

    question_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    expected_answer: str = Field(min_length=1)
    answerable: bool
    category: QuestionCategory
    expected_evidence: list[str] = Field(default_factory=list)
    forbidden_evidence: list[str] = Field(default_factory=list)
    stale_evidence: list[str] = Field(default_factory=list)
    history: list[str] = Field(default_factory=list)

    @field_validator("history")
    @classmethod
    def history_items_must_not_be_blank(cls, value: list[str]) -> list[str]:
        if any(not item.strip() for item in value):
            raise ValueError("history items must not be blank")
        return value


@dataclass(frozen=True)
class SeedPack:
    root: Path
    tenants: tuple[TenantSeed, ...]
    users: tuple[UserSeed, ...]
    documents: tuple[DocumentSeed, ...]
    questions: tuple[EvalQuestion, ...]

    def user_by_id(self, user_id: str) -> UserSeed:
        return next(user for user in self.users if user.user_id == user_id)

    def document_by_revision(self, revision_id: str) -> DocumentSeed:
        return next(document for document in self.documents if document.revision_id == revision_id)


def default_seed_root() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "seed"


def _load_json_array[ModelT: BaseModel](path: Path, model: type[ModelT]) -> list[ModelT]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"{path.name} must contain a JSON array")
    return [model.model_validate(item) for item in payload]


def _load_json_lines[ModelT: BaseModel](path: Path, model: type[ModelT]) -> list[ModelT]:
    records: list[ModelT] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append(model.model_validate_json(line))
        except ValueError as error:
            raise ValueError(f"{path.name}:{line_number}: {error}") from error
    return records


def load_seed_pack(root: Path | None = None) -> SeedPack:
    seed_root = (root or default_seed_root()).resolve()
    tenants = tuple(_load_json_array(seed_root / "tenants.json", TenantSeed))
    users = tuple(_load_json_lines(seed_root / "users.jsonl", UserSeed))
    documents = tuple(_load_json_lines(seed_root / "documents.jsonl", DocumentSeed))
    questions = tuple(_load_json_lines(seed_root / "questions.jsonl", EvalQuestion))

    tenant_by_id = {tenant.tenant_id: tenant for tenant in tenants}
    if len(tenant_by_id) != len(tenants):
        raise ValueError("tenant IDs must be unique")

    user_by_id = {user.user_id: user for user in users}
    if len(user_by_id) != len(users):
        raise ValueError("user IDs must be unique")

    if len({document.revision_id for document in documents}) != len(documents):
        raise ValueError("revision IDs must be unique")

    for user in users:
        tenant = tenant_by_id.get(user.tenant_id)
        if tenant is None:
            raise ValueError(f"unknown tenant for user {user.user_id}")
        if not user.groups.issubset(tenant.groups):
            raise ValueError(f"user {user.user_id} contains undeclared tenant groups")

    for document in documents:
        tenant = tenant_by_id.get(document.tenant_id)
        if tenant is None:
            raise ValueError(f"unknown tenant for document {document.revision_id}")
        if not document.acl_groups.issubset(tenant.groups):
            raise ValueError(f"document {document.revision_id} contains undeclared tenant groups")
        source_path = (seed_root / document.source_path).resolve()
        if not source_path.is_relative_to(seed_root) or not source_path.is_file():
            raise ValueError(f"document {document.revision_id} has an invalid source path")
        document.to_access_scope()

    current_counts = Counter(
        (document.tenant_id, document.logical_document_id)
        for document in documents
        if document.is_current
    )
    logical_documents = {
        (document.tenant_id, document.logical_document_id) for document in documents
    }
    if any(current_counts[key] != 1 for key in logical_documents):
        raise ValueError("every logical document must have exactly one current revision")

    seed = SeedPack(
        root=seed_root,
        tenants=tenants,
        users=users,
        documents=documents,
        questions=questions,
    )
    _validate_questions(seed, questions)
    return seed


def load_supplemental_questions(
    seed: SeedPack,
    filename: str = "multihop_questions.jsonl",
    *,
    existing_ids: set[str] | None = None,
) -> tuple[EvalQuestion, ...]:
    path = (seed.root / filename).resolve()
    if not path.is_relative_to(seed.root) or not path.is_file():
        raise ValueError(f"supplemental question file not found: {filename}")
    questions = tuple(_load_json_lines(path, EvalQuestion))
    _validate_questions(
        seed,
        questions,
        existing_ids={
            question.question_id for question in seed.questions
        }
        | set(existing_ids or ()),
    )
    return questions


def _validate_questions(
    seed: SeedPack,
    questions: tuple[EvalQuestion, ...],
    *,
    existing_ids: set[str] | None = None,
) -> None:
    user_by_id = {user.user_id: user for user in seed.users}
    revision_by_id = {
        document.revision_id: document for document in seed.documents
    }
    question_ids = set(existing_ids or ())
    for question in questions:
        if question.question_id in question_ids:
            raise ValueError(f"duplicate question ID: {question.question_id}")
        question_ids.add(question.question_id)

        user = user_by_id.get(question.user_id)
        if user is None:
            raise ValueError(f"unknown user for question {question.question_id}")
        if question.answerable != bool(question.expected_evidence):
            raise ValueError(f"question {question.question_id} has inconsistent answerability")
        if question.category is QuestionCategory.MULTI_HOP and len(question.expected_evidence) < 2:
            raise ValueError(
                f"question {question.question_id} requires at least two evidence chunks"
            )
        if question.category is QuestionCategory.PERMISSION and (
            question.answerable or not question.forbidden_evidence
        ):
            raise ValueError(f"question {question.question_id} has invalid permission expectations")
        if question.category is QuestionCategory.NO_ANSWER and (
            question.expected_evidence or question.forbidden_evidence
        ):
            raise ValueError(
                f"question {question.question_id} has evidence for an unanswerable case"
            )

        referenced = [
            *question.expected_evidence,
            *question.forbidden_evidence,
            *question.stale_evidence,
        ]
        for revision_id in referenced:
            document = revision_by_id.get(revision_id)
            if document is None:
                raise ValueError(f"question {question.question_id} references unknown revision")
            if document.tenant_id != user.tenant_id:
                raise ValueError(f"question {question.question_id} references another tenant")

        context = user.to_context()
        for revision_id in question.expected_evidence:
            document = revision_by_id[revision_id]
            if not document.is_current:
                raise ValueError(f"question {question.question_id} uses non-current evidence")
            decision = evaluate_document_access(
                context,
                document.to_access_scope(),
            )
            if not decision.allowed:
                raise ValueError(f"question {question.question_id} cannot access its gold evidence")

        for revision_id in question.forbidden_evidence:
            decision = evaluate_document_access(
                context,
                revision_by_id[revision_id].to_access_scope(),
            )
            if decision.allowed:
                raise ValueError(
                    f"question {question.question_id} forbidden evidence is accessible"
                )

        for revision_id in question.stale_evidence:
            document = revision_by_id[revision_id]
            if document.is_current:
                raise ValueError(
                    f"question {question.question_id} marks current evidence as stale"
                )
            if not context.groups.intersection(document.acl_groups):
                raise ValueError(
                    f"question {question.question_id} stale evidence is not accessible"
                )


def main() -> None:
    pack = load_seed_pack()
    category_counts = Counter(question.category.value for question in pack.questions)

    print(f"tenants: {len(pack.tenants)}")
    print(f"users: {len(pack.users)}")
    print(f"document revisions: {len(pack.documents)}")
    print(f"questions: {len(pack.questions)}")
    for category, count in sorted(category_counts.items()):
        print(f"  {category}: {count}")


if __name__ == "__main__":
    main()
