"""Deterministic query decomposition for multi-hop retrieval."""

from __future__ import annotations

import re
from dataclasses import dataclass

_WHITESPACE = re.compile(r"\s+")
_TRAILING_PUNCTUATION = re.compile(r"[?.!,;:]+$")
_COMPARE_PATTERN = re.compile(
    r"^(?:please\s+)?compare\s+(.+?)\s+(?:and|with|versus|vs\.?)\s+(.+?)$",
    re.IGNORECASE,
)
_DIFFERENCE_PATTERN = re.compile(
    r"^(?:what\s+is\s+the\s+)?differences?\s+between\s+(.+?)\s+and\s+(.+?)$",
    re.IGNORECASE,
)
_VERSUS_PATTERN = re.compile(
    r"^(.+?)\s+(?:versus|vs\.?)\s+(.+?)$",
    re.IGNORECASE,
)
_COMPARE_WITH_PATTERN = re.compile(
    r"^(.+?)\s+(?:compare\s+with|compared\s+with|relative\s+to)\s+(.+?)$",
    re.IGNORECASE,
)
_CONJUNCTION_PATTERN = re.compile(r"\s+(?:and|;)\s+", re.IGNORECASE)
_CONTEXT_PATTERN = re.compile(
    r"\b(?:during|after|before|apply\s+to|applies\s+to)\s+([^,?]+)",
    re.IGNORECASE,
)
_NAMED_ENTITY_PATTERN = re.compile(
    r"\b[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*\b(?:\s+\d+(?:\.\d+)?)?"
)
_LEADING_CLAUSE_PATTERN = re.compile(
    r"^(?:for|during|after|before|in|at)\b[^,]*,\s*",
    re.IGNORECASE,
)
_TRAILING_INSTRUCTION_PATTERN = re.compile(
    r"\s+(?:(?:should|must|can|would|will)\b.*|"
    r"(?:apply|applies)|(?:is|are)\s+required)$",
    re.IGNORECASE,
)
_QUESTION_PREFIX_PATTERNS = (
    re.compile(
        r"^(?:what|which|who|when|where|why)\s+"
        r"(?:(?:is|are|was|were|should|must|does|do|can|would)\s+)?"
        r"(?:(?:the|a|an)\s+)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"^how\s+(?:(?:long|quickly|fast|often|much|many)\s+)?"
        r"(?:(?:is|are|was|were|should|must|does|do|can|would)\s+)?"
        r"(?:(?:the|a|an)\s+)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:does|do|is|are|should|must|can|would)\s+(?:(?:the|a|an)\s+)?",
        re.IGNORECASE,
    ),
)
_CONTENT_PATTERN = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_GENERIC_WORDS = frozenset(
    {
        "a", "an", "and", "applies", "apply", "are", "be", "both",
        "can", "compare", "current", "do", "does", "during", "for",
        "from", "how", "in", "is", "it", "must", "of", "on", "or",
        "please", "should", "that", "the", "to", "was", "were", "what",
        "when", "where", "which", "who", "why", "with", "would",
    }
)
_NON_ENTITY_CAPITALIZED = frozenset(
    {
        "after", "are", "before", "compare", "difference", "during",
        "for", "how", "if", "in", "is", "must", "please", "should",
        "what", "when", "where", "which", "who", "why",
    }
)


@dataclass(frozen=True)
class QueryRoute:
    query: str
    kind: str
    weight: float = 1.0

    def __post_init__(self) -> None:
        if not self.query.strip():
            raise ValueError("route query must not be blank")
        if self.weight <= 0:
            raise ValueError("route weight must be positive")


@dataclass(frozen=True)
class QueryPlan:
    original_query: str
    routes: tuple[QueryRoute, ...]


class RuleBasedQueryPlanner:
    """Split comparisons and coordinated questions without an LLM."""

    def __init__(self, *, max_routes: int = 4) -> None:
        if max_routes <= 0:
            raise ValueError("max_routes must be positive")
        self.max_routes = max_routes

    def plan(self, query: str) -> QueryPlan:
        normalized = _WHITESPACE.sub(" ", query).strip()
        if not normalized:
            raise ValueError("query must not be blank")

        shared_context = _shared_context(normalized)
        candidates = _decomposition_candidates(normalized, shared_context)
        routes: list[QueryRoute] = [
            QueryRoute(query=normalized, kind="original")
        ]
        seen = {normalized.casefold()}
        for kind, route_query in candidates:
            folded = route_query.casefold()
            if not route_query or folded in seen:
                continue
            seen.add(folded)
            routes.append(QueryRoute(query=route_query, kind=kind))
            if len(routes) >= self.max_routes:
                break
        return QueryPlan(
            original_query=normalized,
            routes=tuple(routes),
        )


def _decomposition_candidates(
    query: str,
    shared_context: tuple[str, ...],
) -> list[tuple[str, str]]:
    for pattern, prefix in (
        (_COMPARE_PATTERN, "comparison"),
        (_DIFFERENCE_PATTERN, "comparison"),
    ):
        match = pattern.match(query)
        if match is not None:
            return _focused_routes(
                match.group(1),
                match.group(2),
                prefix=prefix,
                shared_context=shared_context,
            )

    versus_match = _VERSUS_PATTERN.match(query)
    if versus_match is not None:
        return _focused_routes(
            versus_match.group(1),
            versus_match.group(2),
            prefix="comparison",
            shared_context=shared_context,
        )

    compare_with = _COMPARE_WITH_PATTERN.match(query)
    if compare_with is not None:
        return _focused_routes(
            compare_with.group(1),
            compare_with.group(2),
            prefix="comparison",
            shared_context=shared_context,
        )

    conjunction = _CONJUNCTION_PATTERN.search(query)
    if conjunction is None:
        return []
    left = query[: conjunction.start()]
    right = query[conjunction.end() :]
    return _focused_routes(
        left,
        right,
        prefix="aspect",
        shared_context=shared_context,
    )


def _focused_routes(
    left: str,
    right: str,
    *,
    prefix: str,
    shared_context: tuple[str, ...],
) -> list[tuple[str, str]]:
    cleaned = (
        _focused_query(left, shared_context),
        _focused_query(right, shared_context),
    )
    if not all(cleaned):
        return []
    if not all(_content_tokens(item) for item in cleaned):
        return []
    return [
        (f"{prefix}_left", cleaned[0]),
        (f"{prefix}_right", cleaned[1]),
    ]


def _focused_query(
    fragment: str,
    shared_context: tuple[str, ...],
) -> str:
    text = _clean_fragment(fragment)
    if not text:
        return ""
    parts = [text]
    base_tokens = set(_content_tokens(text))
    for context in shared_context:
        context_tokens = set(_content_tokens(context))
        if not context_tokens or context_tokens.issubset(base_tokens):
            continue
        parts.append(context)
    return _WHITESPACE.sub(" ", " ".join(parts)).strip()


def _clean_fragment(fragment: str) -> str:
    text = _TRAILING_PUNCTUATION.sub("", fragment.strip())
    text = _LEADING_CLAUSE_PATTERN.sub("", text).strip()
    for pattern in _QUESTION_PREFIX_PATTERNS:
        updated = pattern.sub("", text, count=1).strip()
        if updated != text:
            text = updated
            break
    text = _TRAILING_INSTRUCTION_PATTERN.sub("", text).strip()
    return _WHITESPACE.sub(" ", text).strip(" ,;:")


def _content_tokens(text: str) -> tuple[str, ...]:
    return tuple(
        token.removesuffix("'s")
        for token in _CONTENT_PATTERN.findall(text.lower())
        if token not in _GENERIC_WORDS
    )


def _shared_context(query: str) -> tuple[str, ...]:
    context: list[str] = []
    for match in _NAMED_ENTITY_PATTERN.finditer(query):
        value = match.group(0).strip()
        folded = value.casefold()
        if folded in _NON_ENTITY_CAPITALIZED:
            continue
        if re.fullmatch(r"[A-Z]\d+", value):
            continue
        if value not in context:
            context.append(value)
    for match in _CONTEXT_PATTERN.finditer(query):
        value = _TRAILING_PUNCTUATION.sub("", match.group(1).strip())
        if value and value not in context:
            context.append(value)
    return tuple(context)
