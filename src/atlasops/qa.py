"""Grounded question answering over ACL-filtered retrieval results."""

from __future__ import annotations

from dataclasses import dataclass

from atlasops.access import UserContext
from atlasops.generation import EvidencePassage, GenerationProvider
from atlasops.retrieval import DenseRetrievalService, RetrievedChunk


@dataclass(frozen=True)
class AnswerCitation:
    source_id: str
    chunk_id: str
    parent_chunk_id: str | None
    logical_document_id: str
    revision_id: str
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]


@dataclass(frozen=True)
class AnswerResult:
    question: str
    answer: str
    status: str
    citations: tuple[AnswerCitation, ...]
    model: str | None


class GroundedQAService:
    def __init__(
        self,
        retrieval: DenseRetrievalService,
        generator: GenerationProvider,
        *,
        max_context_chars: int = 8000,
    ) -> None:
        if max_context_chars <= 0:
            raise ValueError("max_context_chars must be positive")
        self.retrieval = retrieval
        self.generator = generator
        self.max_context_chars = max_context_chars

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
        if not retrieval_result.hits:
            return self._insufficient(normalized_question)

        hit_by_source = {
            f"S{index}": hit
            for index, hit in enumerate(retrieval_result.hits, start=1)
        }
        evidence = self._build_evidence(retrieval_result.hits, hit_by_source)
        generated = self.generator.generate(normalized_question, evidence)
        cited_ids = tuple(
            dict.fromkeys(
                source_id
                for source_id in generated.source_ids
                if source_id in hit_by_source
            )
        )
        if not cited_ids:
            return self._insufficient(normalized_question)

        citations = tuple(
            self._citation(source_id, hit_by_source[source_id])
            for source_id in cited_ids
        )
        return AnswerResult(
            question=normalized_question,
            answer=generated.answer,
            status="answered",
            citations=citations,
            model=generated.model,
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
    def _citation(source_id: str, hit: RetrievedChunk) -> AnswerCitation:
        return AnswerCitation(
            source_id=source_id,
            chunk_id=hit.chunk_id,
            parent_chunk_id=hit.parent_chunk_id,
            logical_document_id=hit.logical_document_id,
            revision_id=hit.revision_id,
            page_start=hit.page_start,
            page_end=hit.page_end,
            heading_path=hit.heading_path,
        )

    @staticmethod
    def _insufficient(question: str) -> AnswerResult:
        return AnswerResult(
            question=question,
            answer="The available evidence is insufficient to answer this question.",
            status="insufficient_evidence",
            citations=(),
            model=None,
        )

