"""Grounded question answering over ACL-filtered retrieval results."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from atlasops.access import UserContext
from atlasops.citations import CitationValidator, ValidatedCitation
from atlasops.conversation import (
    ConversationalRetrievalResult,
    ConversationalRetrievalService,
)
from atlasops.generation import (
    EvidencePassage,
    GenerationProvider,
    GenerationResult,
    TokenUsage,
)
from atlasops.multihop import MultiHopRetrievalResult, MultiHopRetrievalService
from atlasops.retrieval import DenseRetrievalService, RetrievedChunk


@dataclass(frozen=True)
class TraceSpan:
    stage: str
    status: str
    duration_ms: float
    details: dict[str, object] = field(default_factory=dict)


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
    trace: tuple[TraceSpan, ...] = ()
    resolved_query: str | None = None
    resolution: str = "unchanged"
    routes: tuple[str, ...] = ()
    usage: TokenUsage = TokenUsage()
    ttft_ms: float | None = None


@dataclass(frozen=True)
class QAStreamEvent:
    event: str
    span: TraceSpan | None = None
    answer: AnswerResult | None = None
    text: str | None = None


@dataclass(frozen=True)
class _RetrievalOutcome:
    hits: tuple[RetrievedChunk, ...]
    resolved_query: str | None = None
    resolution: str = "unchanged"
    routes: tuple[str, ...] = ()
    rejected_stale_revisions: int = 0
    retriever_mode: str = "dense"


class GroundedQAService:
    def __init__(
        self,
        retrieval: (
            DenseRetrievalService
            | MultiHopRetrievalService
            | ConversationalRetrievalService
            | object
        ),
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
        history: tuple[str, ...] | list[str] = (),
        top_k: int = 5,
    ) -> AnswerResult:
        final: AnswerResult | None = None
        for event in self.stream_answer(
            context,
            question,
            history=history,
            top_k=top_k,
        ):
            if event.event == "answer":
                final = event.answer
        if final is None:
            raise RuntimeError("QA pipeline did not produce an answer")
        return final

    def stream_answer(
        self,
        context: UserContext,
        question: str,
        *,
        history: tuple[str, ...] | list[str] = (),
        top_k: int = 5,
    ) -> Iterator[QAStreamEvent]:
        normalized_question = question.strip()
        if not normalized_question:
            raise ValueError("question must not be blank")
        pipeline_started = time.perf_counter()
        spans: list[TraceSpan] = []

        retrieval_started = time.perf_counter()
        outcome = self._run_retrieval(
            context,
            normalized_question,
            history=history,
            top_k=top_k,
        )
        retrieval_details: dict[str, object] = {
            "top_k": top_k,
            "hits": len(outcome.hits),
            "revisions": len({hit.revision_id for hit in outcome.hits}),
            "retriever": outcome.retriever_mode,
        }
        if outcome.resolution != "unchanged":
            retrieval_details["resolution"] = outcome.resolution
            retrieval_details["resolved_query"] = outcome.resolved_query
        if outcome.routes:
            retrieval_details["routes"] = len(outcome.routes)
        if outcome.rejected_stale_revisions:
            retrieval_details["rejected_stale_revisions"] = (
                outcome.rejected_stale_revisions
            )
        retrieval_span = _span(
            "retrieval",
            "ok" if outcome.hits else "empty",
            retrieval_started,
            retrieval_details,
        )
        spans.append(retrieval_span)
        yield QAStreamEvent(event="trace", span=retrieval_span)
        retrieved_revision_ids = tuple(
            dict.fromkeys(hit.revision_id for hit in outcome.hits)
        )
        if not outcome.hits:
            yield QAStreamEvent(
                event="answer",
                answer=_finalize_answer(
                    self._insufficient(
                        normalized_question,
                        retrieved_revision_ids,
                        resolved_query=outcome.resolved_query,
                        resolution=outcome.resolution,
                        routes=outcome.routes,
                    ),
                    spans,
                    pipeline_started,
                ),
            )
            return

        hit_by_source = {
            f"S{index}": hit
            for index, hit in enumerate(outcome.hits, start=1)
        }
        evidence_started = time.perf_counter()
        evidence = self._build_evidence(outcome.hits, hit_by_source)
        evidence_span = _span(
            "evidence_pack",
            "ok" if evidence else "empty",
            evidence_started,
            {
                "passages": len(evidence),
                "context_chars": sum(len(passage.text) for passage in evidence),
                "max_context_chars": self.max_context_chars,
            },
        )
        spans.append(evidence_span)
        yield QAStreamEvent(event="trace", span=evidence_span)
        if not evidence:
            yield QAStreamEvent(
                event="answer",
                answer=_finalize_answer(
                    self._insufficient(
                        normalized_question,
                        retrieved_revision_ids,
                        resolved_query=outcome.resolved_query,
                        resolution=outcome.resolution,
                        routes=outcome.routes,
                    ),
                    spans,
                    pipeline_started,
                ),
            )
            return

        question_for_generation = outcome.resolved_query or normalized_question
        generation_started = time.perf_counter()
        streamed_native = False
        generated: GenerationResult | None = None
        try:
            stream_fn = getattr(self.generator, "stream_generate", None)
            if callable(stream_fn):
                streamed_native = True
                for gen_event in stream_fn(question_for_generation, evidence):
                    if gen_event.event == "token" and gen_event.text:
                        yield QAStreamEvent(event="token", text=gen_event.text)
                    elif gen_event.event == "result" and gen_event.result is not None:
                        generated = gen_event.result
                if generated is None:
                    raise RuntimeError("streaming generator did not produce a final result")
            else:
                generated = self.generator.generate(question_for_generation, evidence)
        except Exception as error:
            generation_span = _span(
                "generation",
                "error",
                generation_started,
                {
                    "error_type": type(error).__name__,
                    "message": str(error)[:300],
                    "streaming": streamed_native,
                },
            )
            spans.append(generation_span)
            yield QAStreamEvent(event="trace", span=generation_span)
            raise
        gen_details: dict[str, object] = {
            "model": generated.model,
            "answer_chars": len(generated.answer),
            "generated_citations": len(generated.citations),
            "streaming": streamed_native,
            "prompt_tokens": generated.usage.prompt_tokens,
            "completion_tokens": generated.usage.completion_tokens,
            "total_tokens": generated.usage.total_tokens,
        }
        if generated.ttft_ms is not None:
            gen_details["ttft_ms"] = generated.ttft_ms
        generation_span = _span(
            "generation",
            "ok",
            generation_started,
            gen_details,
        )
        spans.append(generation_span)
        yield QAStreamEvent(event="trace", span=generation_span)

        evidence_by_source = {
            passage.source_id: passage for passage in evidence
        }
        validation_started = time.perf_counter()
        validation = self.citation_validator.validate(
            answer=generated.answer,
            citations=generated.citations,
            evidence_by_source=evidence_by_source,
            hit_by_source=hit_by_source,
        )
        validation_span = _span(
            "citation_validation",
            "valid" if validation.valid else "invalid",
            validation_started,
            {
                "valid_citations": len(validation.citations),
                "errors": len(validation.errors),
            },
        )
        spans.append(validation_span)
        yield QAStreamEvent(event="trace", span=validation_span)
        if not validation.valid:
            yield QAStreamEvent(
                event="answer",
                answer=_finalize_answer(
                    AnswerResult(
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
                        resolved_query=outcome.resolved_query,
                        resolution=outcome.resolution,
                        routes=outcome.routes,
                        usage=generated.usage,
                        ttft_ms=generated.ttft_ms,
                    ),
                    spans,
                    pipeline_started,
                ),
            )
            return
        cited_source_ids = frozenset(
            citation.source_id for citation in validation.citations
        )
        yield QAStreamEvent(
            event="answer",
            answer=_finalize_answer(
                AnswerResult(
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
                    resolved_query=outcome.resolved_query,
                    resolution=outcome.resolution,
                    routes=outcome.routes,
                    usage=generated.usage,
                    ttft_ms=generated.ttft_ms,
                ),
                spans,
                pipeline_started,
            ),
        )

    def _run_retrieval(
        self,
        context: UserContext,
        question: str,
        *,
        history: tuple[str, ...] | list[str],
        top_k: int,
    ) -> _RetrievalOutcome:
        if isinstance(self.retrieval, ConversationalRetrievalService):
            conv: ConversationalRetrievalResult = self.retrieval.search_with_trace(
                context,
                question,
                history=history,
                top_k=top_k,
            )
            return _RetrievalOutcome(
                hits=conv.retrieval.hits,
                resolved_query=conv.resolved_query,
                resolution=conv.resolution,
                routes=tuple(route.query for route in conv.retrieval.routes),
                rejected_stale_revisions=len(
                    conv.retrieval.rejected_stale_revision_ids
                ),
                retriever_mode="conversation_multihop",
            )
        if isinstance(self.retrieval, MultiHopRetrievalService):
            mh: MultiHopRetrievalResult = self.retrieval.search_with_trace(
                context,
                question,
                top_k=top_k,
            )
            return _RetrievalOutcome(
                hits=mh.hits,
                resolved_query=question,
                resolution="unchanged",
                routes=tuple(route.query for route in mh.routes),
                rejected_stale_revisions=len(mh.rejected_stale_revision_ids),
                retriever_mode="multihop",
            )
        result = self.retrieval.search(context, question, top_k=top_k)
        retriever_mode = (
            result.hits[0].retriever
            if result.hits
            else type(self.retrieval).__name__.lower()
        )
        return _RetrievalOutcome(
            hits=result.hits,
            resolved_query=question,
            resolution="unchanged",
            retriever_mode=retriever_mode,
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
        *,
        resolved_query: str | None = None,
        resolution: str = "unchanged",
        routes: tuple[str, ...] = (),
    ) -> AnswerResult:
        return AnswerResult(
            question=question,
            answer="The available evidence is insufficient to answer this question.",
            status="insufficient_evidence",
            citations=(),
            model=None,
            validation_errors=("no_retrieval_evidence",),
            retrieved_revision_ids=retrieved_revision_ids,
            resolved_query=resolved_query,
            resolution=resolution,
            routes=routes,
        )


def _span(
    stage: str,
    status: str,
    started: float,
    details: dict[str, object],
) -> TraceSpan:
    return TraceSpan(
        stage=stage,
        status=status,
        duration_ms=round((time.perf_counter() - started) * 1000, 3),
        details=details,
    )


def _finalize_answer(
    answer: AnswerResult,
    spans: list[TraceSpan],
    pipeline_started: float,
) -> AnswerResult:
    total = _span(
        "total",
        answer.status,
        pipeline_started,
        {"stages": len(spans)},
    )
    return replace(answer, trace=tuple([*spans, total]))
