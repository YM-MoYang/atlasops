"""Qdrant pre-filters for tenant-safe dense retrieval."""

from __future__ import annotations

from qdrant_client.models import (
    DatetimeRange,
    FieldCondition,
    Filter,
    IsNullCondition,
    MatchAny,
    MatchValue,
    PayloadField,
)

from atlasops.access import RetrievalScope


def build_dense_query_filter(scope: RetrievalScope) -> Filter:
    effective_from_filter = Filter(
        should=[
            IsNullCondition(
                is_null=PayloadField(key="effective_from"),
            ),
            FieldCondition(
                key="effective_from",
                range=DatetimeRange(lte=scope.as_of),
            ),
        ]
    )
    effective_to_filter = Filter(
        should=[
            IsNullCondition(
                is_null=PayloadField(key="effective_to"),
            ),
            FieldCondition(
                key="effective_to",
                range=DatetimeRange(gt=scope.as_of),
            ),
        ]
    )
    return Filter(
        must=[
            FieldCondition(
                key="tenant_id",
                match=MatchValue(value=scope.tenant_id),
            ),
            FieldCondition(
                key="chunk_kind",
                match=MatchValue(value="child"),
            ),
            FieldCondition(
                key="is_current",
                match=MatchValue(value=True),
            ),
            FieldCondition(
                key="acl_groups",
                match=MatchAny(any=sorted(scope.allowed_groups)),
            ),
            effective_from_filter,
            effective_to_filter,
        ]
    )

