"""Deterministic multi-turn reference resolution over multi-hop retrieval."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from atlasops.access import UserContext
from atlasops.multihop import (
    MultiHopRetrievalResult,
    MultiHopRetrievalService,
)
from atlasops.retrieval import RetrievalResult

_WHITESPACE = re.compile(r"\s+")
_CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_REFERENCE_PATTERN = re.compile(
    r"\b(?:it|they|them|their|this|that|these|those|there)\b",
    re.IGNORECASE,
)
_ELLIPTICAL_PATTERN = re.compile(
    r"^(what|how)\s+about\s+",
    re.IGNORECASE,
)
_ZH_REFERENCE_PATTERN = re.compile(
    r"(?:它们|他们|这个|那个|这些|那些|它|其|该项|该策略|该文档)"
)
_ZH_ELLIPTICAL_PATTERN = re.compile(
    r"^(?:那|那么|另外|还有|至于)(.+?)(?:呢|怎么样|如何|是多少|多久|怎么处理)[？?。!！]*$"
)
_ZH_SHORT_FOLLOWUP_PATTERN = re.compile(
    r"^(?:那|那么|另外|还有)(?:它|它们)?(.+)[？?。!！]*$"
)
_FOCUS_PREFIX_PATTERNS = (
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
)
_TRAILING_PREDICATE = re.compile(
    r"\s+(?:retained|encrypted|rotated|revoked|required|allowed|"
    r"kept|stored|reviewed|checked|monitored|applied|available|"
    r"used|valid|owned|listed|recorded)$",
    re.IGNORECASE,
)
_ZH_LEADING_PREFIX = re.compile(r"^(?:请问|帮我查一下|查一下|告诉我|关于)")
_ZH_TRAILING_QUESTION = re.compile(
    r"(?:的)?(?:保留多久|保留多少天|保留时间是多久|保留期是多久|周期是多少|轮换周期是多少|"
    r"多久轮换一次|如何加密|怎么加密|是什么|是多少|有哪些|由谁负责|怎么处理|应定级为什么|"
    r"需要什么条件|什么时候生效|有效期多久|多久|多少|吗|呢)$"
)


@dataclass(frozen=True)
class ResolvedQuery:
    original_query: str
    resolved_query: str
    resolution: str
    history_used: tuple[str, ...]


@dataclass(frozen=True)
class ConversationalRetrievalResult:
    original_query: str
    resolved_query: str
    resolution: str
    history_used: tuple[str, ...]
    retrieval: MultiHopRetrievalResult


class ConversationQueryResolver:
    """Resolve English and Chinese pronouns/elliptical follow-ups without an LLM."""

    def resolve(
        self,
        query: str,
        *,
        history: tuple[str, ...] | list[str] = (),
    ) -> ResolvedQuery:
        normalized = _WHITESPACE.sub(" ", query).strip()
        if not normalized:
            raise ValueError("query must not be blank")
        prior = tuple(
            item.strip()
            for item in history
            if item and item.strip()
        )
        if not prior or not self._needs_history(normalized):
            return ResolvedQuery(
                original_query=normalized,
                resolved_query=normalized,
                resolution="unchanged",
                history_used=(),
            )

        previous = prior[-1]
        focus = _focus_phrase(previous)
        if not focus:
            return ResolvedQuery(
                original_query=normalized,
                resolved_query=normalized,
                resolution="unchanged",
                history_used=(),
            )

        if _ELLIPTICAL_PATTERN.search(normalized):
            resolved = _ELLIPTICAL_PATTERN.sub(
                lambda match: f"{match.group(1)} about {focus}: ",
                normalized,
                count=1,
            )
            resolution = "elliptical_context"
        elif _REFERENCE_PATTERN.search(normalized):
            resolved = _REFERENCE_PATTERN.sub(focus, normalized, count=1)
            resolution = "pronoun_resolution"
        elif _ZH_REFERENCE_PATTERN.search(normalized):
            resolved = _ZH_REFERENCE_PATTERN.sub(focus, normalized, count=1)
            resolution = "pronoun_resolution"
        elif _ZH_ELLIPTICAL_PATTERN.match(normalized):
            resolved = f"关于{focus}，{normalized}"
            resolution = "elliptical_context"
        elif _ZH_SHORT_FOLLOWUP_PATTERN.match(normalized):
            resolved = f"关于{focus}，{normalized}"
            resolution = "elliptical_context"
        else:
            resolved = normalized
            resolution = "unchanged"

        if resolved == normalized:
            return ResolvedQuery(
                original_query=normalized,
                resolved_query=normalized,
                resolution="unchanged",
                history_used=(),
            )
        return ResolvedQuery(
            original_query=normalized,
            resolved_query=_WHITESPACE.sub(" ", resolved).strip(),
            resolution=resolution,
            history_used=(previous,),
        )

    @staticmethod
    def _needs_history(query: str) -> bool:
        return bool(
            _REFERENCE_PATTERN.search(query)
            or _ELLIPTICAL_PATTERN.search(query)
            or _ZH_REFERENCE_PATTERN.search(query)
            or _ZH_ELLIPTICAL_PATTERN.match(query)
            or _ZH_SHORT_FOLLOWUP_PATTERN.match(query)
        )


class ConversationalRetrievalService:
    def __init__(
        self,
        retrieval: MultiHopRetrievalService,
        *,
        resolver: ConversationQueryResolver | None = None,
    ) -> None:
        self.retrieval = retrieval
        self.resolver = resolver or ConversationQueryResolver()

    def search(
        self,
        context: UserContext,
        query: str,
        *,
        history: tuple[str, ...] | list[str] = (),
        top_k: int = 5,
        at: datetime | None = None,
    ) -> RetrievalResult:
        result = self.search_with_trace(
            context,
            query,
            history=history,
            top_k=top_k,
            at=at,
        )
        return RetrievalResult(
            query=result.resolved_query,
            hits=result.retrieval.hits,
            status=result.retrieval.status,
        )

    def search_with_trace(
        self,
        context: UserContext,
        query: str,
        *,
        history: tuple[str, ...] | list[str] = (),
        top_k: int = 5,
        at: datetime | None = None,
    ) -> ConversationalRetrievalResult:
        resolved = self.resolver.resolve(query, history=history)
        retrieval = self.retrieval.search_with_trace(
            context,
            resolved.resolved_query,
            top_k=top_k,
            at=at,
        )
        return ConversationalRetrievalResult(
            original_query=resolved.original_query,
            resolved_query=resolved.resolved_query,
            resolution=resolved.resolution,
            history_used=resolved.history_used,
            retrieval=retrieval,
        )


def _focus_phrase(question: str) -> str:
    text = _WHITESPACE.sub(" ", question).strip().rstrip("?.!？。！")
    if _CJK_PATTERN.search(text):
        text = _ZH_LEADING_PREFIX.sub("", text, count=1).strip()
        text = _ZH_TRAILING_QUESTION.sub("", text, count=1).strip()
        return text.strip(" ,;:，；：的")
    for pattern in _FOCUS_PREFIX_PATTERNS:
        updated = pattern.sub("", text, count=1).strip()
        if updated != text:
            text = updated
            break
    text = _TRAILING_PREDICATE.sub("", text).strip()
    return text.strip(" ,;:")
