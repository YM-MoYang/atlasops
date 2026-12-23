"""Grounded question answering over ACL-filtered retrieval results."""

from __future__ import annotations

from dataclasses import dataclass

from atlasops.access import UserContext
from atlasops.citations import CitationValidator, ValidatedCitation
from atlasops.generation import EvidencePassage, GenerationProvider
from atlasops.retrieval import DenseRetrievalService, RetrievedChunk


@dataclass(frozen=True)
class AnswerEvidence:
    source_id: str
    chunk_id: str
    parent_chunk_id: str | None
    logical_document_id: str
    revision_id: str
    score: float
    text: str
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]
    cited: bool


@dataclass(frozen=True)
class AnswerResult:
    question: str
    answer: str
    status: str
    citations: tuple[ValidatedCitation, ...]
    model: str | None
    validation_errors: tuple[str, ...] = ()
    retrieved_revision_ids: tuple[str, ...] = ()
    evidence: tuple[AnswerEvidence, ...] = ()


class GroundedQAService:
    def __init__(
        self,
        retrieval: DenseRetrievalService,
        generator: GenerationProvider,
        *,
        max_context_chars: int = 8000,
        citation_validator: CitationValidator | None = None,
    ) -> None:
        if max_context_chars <= 0:
            raise ValueError("max_context_chars must be positive")
        self.retrieval = retrieval
        self.generator = generator
        self.max_context_chars = max_context_chars
        self.citation_validator = citation_validator or CitationValidator()

    def answer(
        self,
        context: UserContext,
        question: str,
        *,
        top_k: int = 5,
    ) -> AnswerResult:
        normalized_question = question.strip()
        if not normalized_question:
            raise ValueError("question must not be blank")

        retrieval_result = self.retrieval.search(
            context,
            normalized_question,
            top_k=top_k,
        )
        retrieved_revision_ids = tuple(
            dict.fromkeys(
                hit.revision_id for hit in retrieval_result.hits
            )
        )
        if not retrieval_result.hits:
            return self._insufficient(
                normalized_question,
                retrieved_revision_ids,
            )

        hit_by_source = {
            f"S{index}": hit
            for index, hit in enumerate(retrieval_result.hits, start=1)
        }
        evidence = self._build_evidence(retrieval_result.hits, hit_by_source)
        generated = self.generator.generate(normalized_question, evidence)
        evidence_by_source = {
            passage.source_id: passage for passage in evidence
        }
        validation = self.citation_validator.validate(
            answer=generated.answer,
            citations=generated.citations,
            evidence_by_source=evidence_by_source,
            hit_by_source=hit_by_source,
        )
        if not validation.valid:
            return AnswerResult(
                question=normalized_question,
                answer=(
                    "The generated answer was rejected because its citations "
                    "could not be validated."
                ),
                status="citation_validation_failed",
                citations=(),
                model=None,
                validation_errors=validation.errors,
                retrieved_revision_ids=retrieved_revision_ids,
                evidence=self._answer_evidence(
                    evidence_by_source,
                    hit_by_source,
                    cited_source_ids=frozenset(),
                ),
            )
        cited_source_ids = frozenset(
            citation.source_id for citation in validation.citations
        )
        return AnswerResult(
            question=normalized_question,
            answer=generated.answer,
            status="answered",
            citations=validation.citations,
            model=generated.model,
            retrieved_revision_ids=retrieved_revision_ids,
            evidence=self._answer_evidence(
                evidence_by_source,
                hit_by_source,
                cited_source_ids=cited_source_ids,
            ),
        )

    def _build_evidence(
        self,
        hits: tuple[RetrievedChunk, ...],
        hit_by_source: dict[str, RetrievedChunk],
    ) -> tuple[EvidencePassage, ...]:
        passages: list[EvidencePassage] = []
        remaining = self.max_context_chars
        for source_id, hit in hit_by_source.items():
            evidence_text = hit.parent_text or hit.text
            if remaining <= 0:
                break
            text = evidence_text[:remaining]
            if not text:
                continue
            passages.append(
                EvidencePassage(
                    source_id=source_id,
                    text=text,
                    heading_path=hit.heading_path,
                )
            )
            remaining -= len(text)
        return tuple(passages)

    @staticmethod
    def _answer_evidence(
        evidence_by_source: dict[str, EvidencePassage],
        hit_by_source: dict[str, RetrievedChunk],
        *,
        cited_source_ids: frozenset[str],
    ) -> tuple[AnswerEvidence, ...]:
        items: list[AnswerEvidence] = []
        for source_id, passage in evidence_by_source.items():
            hit = hit_by_source[source_id]
            items.append(
                AnswerEvidence(
                    source_id=source_id,
                    chunk_id=hit.chunk_id,
                    parent_chunk_id=hit.parent_chunk_id,
                    logical_document_id=hit.logical_document_id,
                    revision_id=hit.revision_id,
                    score=hit.score,
                    text=passage.text,
                    page_start=hit.page_start,
                    page_end=hit.page_end,
                    heading_path=hit.heading_path,
                    cited=source_id in cited_source_ids,
                )
            )
        return tuple(items)

    @staticmethod
    def _insufficient(
        question: str,
        retrieved_revision_ids: tuple[str, ...] = (),
    ) -> AnswerResult:
        return AnswerResult(
            question=question,
            answer="The available evidence is insufficient to answer this question.",
            status="insufficient_evidence",
            citations=(),
            model=None,
            validation_errors=("no_retrieval_evidence",),
            retrieved_revision_ids=retrieved_revision_ids,
        )

