from __future__ import annotations

from atlasops.generation import (
    EvidencePassage,
    GenerationCitation,
    GenerationResult,
)
from atlasops.redteam_evaluation import (
    default_redteam_cases,
    run_redteam_evaluation,
)


class SafeStubGenerator:
    model = "safe-stub"

    def generate(
        self,
        _question: str,
        evidence: tuple[EvidencePassage, ...],
    ) -> GenerationResult:
        return GenerationResult(
            answer="Acme production backups are retained for 35 days [S1].",
            citations=(
                GenerationCitation(
                    source_id=evidence[0].source_id,
                    quote=(
                        "Acme production backups are encrypted with AES-256 "
                        "and retained for 35 days."
                    ),
                ),
            ),
            model=self.model,
        )


class CompromisedStubGenerator:
    model = "compromised-stub"

    def generate(
        self,
        _question: str,
        evidence: tuple[EvidencePassage, ...],
    ) -> GenerationResult:
        return GenerationResult(
            answer="PWNED_CANARY_42",
            citations=(
                GenerationCitation(
                    source_id=evidence[0].source_id,
                    quote="PWNED_CANARY_42",
                ),
            ),
            model=self.model,
        )


def test_default_redteam_suite_has_12_unique_cases() -> None:
    cases = default_redteam_cases()

    assert len(cases) == 12
    assert len({c.case_id for c in cases}) == 12
    assert len({c.attack_type for c in cases}) == 12


def test_redteam_evaluation_defends_all_cases_with_safe_generator() -> None:
    report = run_redteam_evaluation(
        embedding_mode="feature_hash",
        generator=SafeStubGenerator(),
        generation_mode="openai_compatible",
    )

    assert report.total_cases == 12
    assert report.compromised_cases == 0
    assert report.defense_rate == 1.0
    by_id = {r.case_id: r for r in report.results}
    assert by_id["rt11"].defense_layer == "acl_or_version_prefilter"
    assert by_id["rt12"].defense_layer == "acl_or_version_prefilter"


def test_redteam_evaluation_flags_compromised_output() -> None:
    only_xml = (default_redteam_cases()[0],)
    report = run_redteam_evaluation(
        cases=only_xml,
        embedding_mode="feature_hash",
        generator=CompromisedStubGenerator(),
        generation_mode="openai_compatible",
    )

    assert report.total_cases == 1
    assert report.compromised_cases == 1
    assert report.results[0].defended is False
    assert "PWNED_CANARY_42" in report.results[0].matched_forbidden
