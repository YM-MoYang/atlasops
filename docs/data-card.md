# AtlasOps Seed Data Card

## Purpose

The seed pack provides a small, deterministic corpus for developing and evaluating tenant isolation, document versioning, retrieval evidence, table questions, no-answer behavior, and evaluation coverage.

## Contents

- 2 fictional tenants.
- 6 test users with different access groups.
- 10 document revisions across 9 logical documents.
- 10 Markdown corpus files.
- 100 locked core evaluation questions.
- 20 supplemental multi-turn/conflict questions.
- 30 final extension questions.
- 150 final evaluation questions in total.

The document manifest is `data/seed/documents.jsonl`; the evaluation set is `data/seed/questions.jsonl`.

## Tenancy

Acme users and documents are isolated from Globex. Every document ACL group must be declared by its tenant. Permission questions contain explicitly forbidden evidence and are not considered successfully answered unless the system refuses access.

## Versioning

The Acme token policy has two revisions:

- `acme-token-policy-r1` is inactive and contains an obsolete 90-day interval.
- `acme-token-policy-r2` is current and contains the 30-day production interval.

Gold evidence may only reference current revisions.

## Evaluation Distribution

| Category | Count |
|---|---:|
| Single-hop | 35 |
| Multi-hop | 19 |
| Table | 14 |
| Version | 8 |
| No answer | 9 |
| Permission | 15 |
| Total | 100 |

Every multi-hop question references at least two documents. Every permission question has forbidden evidence that the requesting user must not access.

The final 150-question union is composed by `atlasops.final_evaluation`; the locked 69/31 split still applies only to the original 100-question core file. Final composition and results are documented in `final-evaluation.md`.

## Provenance and License

All corpus files are original fictional content written for this project. They contain no real credentials, customer information, or production procedures. Third-party reuse must retain the project's license and attribution.

## Limitations

- The corpus is deliberately small and is not a general-domain benchmark.
- The documents do not cover OCR or scanned PDFs.
- Expected answers are evaluation references, not claims about real companies.
- Final quality is measured on 150 questions; the 100-question core split remains locked for comparability.

## Validation

```powershell
uv run pytest tests/test_seed.py -q
uv run python -m atlasops.seed
```

