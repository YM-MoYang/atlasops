from __future__ import annotations

import pytest

from atlasops.chunking import (
    ChunkingConfig,
    ChunkKind,
    ParentChildChunker,
)
from atlasops.parsing import ParsedChunk, ParsedDocument, estimate_tokens


def parsed_chunk(
    ordinal: int,
    text: str,
    *,
    heading: tuple[str, ...],
    page: int | None = None,
) -> ParsedChunk:
    return ParsedChunk(
        ordinal=ordinal,
        text=text,
        token_count=estimate_tokens(text),
        page_start=page,
        page_end=page,
        heading_path=heading,
    )


def test_parent_groups_small_blocks_and_creates_child_links() -> None:
    parsed = ParsedDocument(
        media_type="text/markdown",
        chunks=(
            parsed_chunk(0, "One short paragraph.", heading=("Runbook",)),
            parsed_chunk(1, "Another short paragraph.", heading=("Runbook",)),
        ),
    )

    result = ParentChildChunker(
        ChunkingConfig(parent_target_tokens=20, child_target_tokens=10)
    ).split(parsed)

    assert result.parent_count == 1
    assert result.child_count == 2
    parent = next(chunk for chunk in result.chunks if chunk.kind is ChunkKind.PARENT)
    children = [chunk for chunk in result.chunks if chunk.kind is ChunkKind.CHILD]
    assert all(child.parent_ordinal == parent.ordinal for child in children)
    assert "One short paragraph." in parent.content
    assert "Another short paragraph." in parent.content


def test_heading_change_starts_new_parent() -> None:
    parsed = ParsedDocument(
        media_type="text/markdown",
        chunks=(
            parsed_chunk(0, "Detect the issue.", heading=("Detection",)),
            parsed_chunk(1, "Rollback safely.", heading=("Rollback",)),
        ),
    )

    result = ParentChildChunker(
        ChunkingConfig(parent_target_tokens=20, child_target_tokens=10)
    ).split(parsed)

    assert result.parent_count == 2
    parents = [chunk for chunk in result.chunks if chunk.kind is ChunkKind.PARENT]
    assert [parent.heading_path for parent in parents] == [
        ("Detection",),
        ("Rollback",),
    ]


def test_long_block_is_split_to_child_budget() -> None:
    parsed = ParsedDocument(
        media_type="application/pdf",
        chunks=(
            parsed_chunk(
                0,
                "alpha beta gamma delta epsilon zeta eta theta iota kappa",
                heading=(),
                page=3,
            ),
        ),
    )

    result = ParentChildChunker(
        ChunkingConfig(parent_target_tokens=10, child_target_tokens=3)
    ).split(parsed)

    assert result.parent_count >= 1
    assert result.child_count > 1
    assert all(
        chunk.token_count <= 3
        for chunk in result.chunks
        if chunk.kind is ChunkKind.CHILD
    )
    assert all(
        chunk.page_start == 3 and chunk.page_end == 3
        for chunk in result.chunks
    )


def test_invalid_chunking_budget_is_rejected() -> None:
    with pytest.raises(ValueError, match="child budget"):
        ChunkingConfig(parent_target_tokens=10, child_target_tokens=11)

