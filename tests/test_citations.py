from __future__ import annotations

from atlasops.citations import CitationValidator
from atlasops.generation import EvidencePassage, GenerationCitation
from atlasops.retrieval import RetrievedChunk

SOURCE_TEXT = (
    "Payment Runbook\n\nRollback the previous payment release.\n\n"
    "Notify the incident commander."
)
EVIDENCE = {
    "S1": EvidencePassage(
        source_id="S1",
        text=SOURCE_TEXT,
        heading_path=("Runbook", "Rollback"),
    )
}
HITS = {
    "S1": RetrievedChunk(
        chunk_id="rev:child",
        parent_chunk_id="rev:parent",
        logical_document_id="payment-runbook",
        revision_id="rev",
        score=0.91,
        text="Rollback the previous payment release.",
        parent_text=SOURCE_TEXT,
        page_start=2,
        page_end=3,
        heading_path=("Runbook", "Rollback"),
    )
}


def test_valid_citation_returns_verified_locator_and_span() -> None:
    result = CitationValidator().validate(
        answer="Rollback the previous payment release.",
        citations=(
            GenerationCitation(
                source_id="S1",
                quote="Rollback the previous payment release.",
            ),
        ),
        evidence_by_source=EVIDENCE,
        hit_by_source=HITS,
    )

    assert result.valid is True
    assert result.errors == ()
    citation = result.citations[0]
    assert citation.source_id == "S1"
    assert citation.revision_id == "rev"
    assert citation.chunk_id == "rev:child"
    assert citation.parent_chunk_id == "rev:parent"
    assert citation.page_start == 2
    assert citation.page_end == 3
    assert citation.evidence_field == "parent"
    assert citation.quote == "Rollback the previous payment release."
    assert citation.evidence_start == 17
    assert citation.evidence_end == 55


def test_whitespace_normalized_quote_maps_to_original_span() -> None:
    result = CitationValidator().validate(
        answer="Rollback the previous payment release.",
        citations=(
            GenerationCitation(
                source_id="S1",
                quote="Rollback   the previous payment\nrelease.",
            ),
        ),
        evidence_by_source=EVIDENCE,
        hit_by_source=HITS,
    )

    assert result.valid is True
    assert result.citations[0].quote == "Rollback the previous payment release."


def test_unknown_source_and_fabricated_quote_are_rejected() -> None:
    result = CitationValidator().validate(
        answer="Rollback the previous payment release.",
        citations=(
            GenerationCitation(source_id="S9", quote="A real-looking quote."),
            GenerationCitation(
                source_id="S1",
                quote="Delete every production database.",
            ),
        ),
        evidence_by_source=EVIDENCE,
        hit_by_source=HITS,
    )

    assert result.valid is False
    assert result.citations == ()
    assert "unknown_source_id:S9" in result.errors
    assert "quote_not_in_evidence:S1" in result.errors


def test_short_quote_and_unsupported_answer_are_rejected() -> None:
    result = CitationValidator().validate(
        answer="Launch the satellite tomorrow morning.",
        citations=(
            GenerationCitation(source_id="S1", quote="Roll"),
        ),
        evidence_by_source=EVIDENCE,
        hit_by_source=HITS,
    )

    assert result.valid is False
    assert "quote_too_short:S1" in result.errors
    assert "answer_not_supported_by_quotes" in result.errors


def test_missing_citations_are_rejected() -> None:
    result = CitationValidator().validate(
        answer="Rollback the previous payment release.",
        citations=(),
        evidence_by_source=EVIDENCE,
        hit_by_source=HITS,
    )

    assert result.valid is False
    assert result.errors == ("citations_required",)


def test_cross_script_chinese_answer_with_verbatim_english_quote_passes() -> None:
    result = CitationValidator().validate(
        answer="发生故障时应立即回滚上一次支付服务发布 [S1]。",
        citations=(
            GenerationCitation(
                source_id="S1",
                quote="Rollback the previous payment release.",
            ),
        ),
        evidence_by_source=EVIDENCE,
        hit_by_source=HITS,
    )

    assert result.valid is True
    assert result.errors == ()
    assert result.citations[0].quote == "Rollback the previous payment release."

