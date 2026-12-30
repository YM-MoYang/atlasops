"""Strict validation of structured answer citations."""

from __future__ import annotations

import re
from dataclasses import dataclass

from atlasops.generation import EvidencePassage, GenerationCitation
from atlasops.retrieval import RetrievedChunk

TOKEN_PATTERN = re.compile(r"[a-z0-9]+")
CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


@dataclass(frozen=True)
class ValidatedCitation:
    source_id: str
    chunk_id: str
    parent_chunk_id: str | None
    logical_document_id: str
    revision_id: str
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]
    quote: str
    evidence_field: str
    evidence_start: int
    evidence_end: int


@dataclass(frozen=True)
class CitationValidationResult:
    valid: bool
    citations: tuple[ValidatedCitation, ...]
    errors: tuple[str, ...]


def _normalized_with_offsets(text: str) -> tuple[str, list[int]]:
    normalized: list[str] = []
    offsets: list[int] = []
    previous_was_space = False
    for index, character in enumerate(text):
        if character.isspace():
            if normalized and not previous_was_space:
                normalized.append(" ")
                offsets.append(index)
            previous_was_space = True
            continue
        normalized.append(character)
        offsets.append(index)
        previous_was_space = False
    return "".join(normalized).rstrip(), offsets[: len("".join(normalized).rstrip())]


def _find_span(text: str, quote: str) -> tuple[int, int] | None:
    direct = text.find(quote)
    if direct >= 0:
        return direct, direct + len(quote)

    normalized_text, offsets = _normalized_with_offsets(text)
    normalized_quote, _quote_offsets = _normalized_with_offsets(quote.strip())
    position = normalized_text.find(normalized_quote)
    if position < 0 or not normalized_quote:
        return None
    original_start = offsets[position]
    original_end = offsets[position + len(normalized_quote) - 1] + 1
    return original_start, original_end


def _lexical_tokens(text: str) -> set[str]:
    words = TOKEN_PATTERN.findall(text.lower())
    cjk = CJK_PATTERN.findall(text)
    return set(words + cjk)


class CitationValidator:
    def __init__(
        self,
        *,
        min_quote_chars: int = 8,
        min_answer_support: float = 0.2,
    ) -> None:
        if min_quote_chars <= 0:
            raise ValueError("min_quote_chars must be positive")
        if not 0.0 <= min_answer_support <= 1.0:
            raise ValueError("min_answer_support must be between 0 and 1")
        self.min_quote_chars = min_quote_chars
        self.min_answer_support = min_answer_support

    def validate(
        self,
        *,
        answer: str,
        citations: tuple[GenerationCitation, ...],
        evidence_by_source: dict[str, EvidencePassage],
        hit_by_source: dict[str, RetrievedChunk],
    ) -> CitationValidationResult:
        errors: list[str] = []
        validated: list[ValidatedCitation] = []
        if not citations:
            return CitationValidationResult(
                valid=False,
                citations=(),
                errors=("citations_required",),
            )

        for citation in citations:
            source_id = citation.source_id
            evidence = evidence_by_source.get(source_id)
            hit = hit_by_source.get(source_id)
            if evidence is None or hit is None:
                errors.append(f"unknown_source_id:{source_id}")
                continue

            quote = citation.quote.strip()
            if len(quote) < self.min_quote_chars:
                errors.append(f"quote_too_short:{source_id}")
                continue
            if _find_span(evidence.text, quote) is None:
                errors.append(f"quote_not_in_evidence:{source_id}")
                continue

            if hit.parent_text is not None:
                evidence_field = "parent"
                source_text = hit.parent_text
            else:
                evidence_field = "child"
                source_text = hit.text
            span = _find_span(source_text, quote)
            if span is None:
                errors.append(f"quote_not_in_stored_evidence:{source_id}")
                continue
            start, end = span
            validated.append(
                ValidatedCitation(
                    source_id=source_id,
                    chunk_id=hit.chunk_id,
                    parent_chunk_id=hit.parent_chunk_id,
                    logical_document_id=hit.logical_document_id,
                    revision_id=hit.revision_id,
                    page_start=hit.page_start,
                    page_end=hit.page_end,
                    heading_path=hit.heading_path,
                    quote=source_text[start:end],
                    evidence_field=evidence_field,
                    evidence_start=start,
                    evidence_end=end,
                )
            )

        answer_tokens = _lexical_tokens(answer)
        quote_tokens = set().union(
            *(_lexical_tokens(citation.quote) for citation in validated)
        ) if validated else set()
        support = (
            len(answer_tokens & quote_tokens) / len(answer_tokens)
            if answer_tokens
            else 0.0
        )
        answer_has_cjk = bool(CJK_PATTERN.search(answer))
        quote_has_cjk = any(
            bool(CJK_PATTERN.search(citation.quote)) for citation in validated
        )
        cross_script = bool(validated) and (answer_has_cjk != quote_has_cjk)
        if not validated or (
            not cross_script and support < self.min_answer_support
        ):
            errors.append("answer_not_supported_by_quotes")

        if errors:
            return CitationValidationResult(
                valid=False,
                citations=(),
                errors=tuple(dict.fromkeys(errors)),
            )
        return CitationValidationResult(
            valid=True,
            citations=tuple(validated),
            errors=(),
        )

