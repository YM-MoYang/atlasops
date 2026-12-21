"""Parent/child chunking over parsed document blocks."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from atlasops.parsing import ParsedDocument, estimate_tokens


class ChunkKind(StrEnum):
    PARENT = "parent"
    CHILD = "child"


@dataclass(frozen=True)
class ChunkingConfig:
    parent_target_tokens: int = 800
    child_target_tokens: int = 200

    def __post_init__(self) -> None:
        if self.parent_target_tokens <= 0 or self.child_target_tokens <= 0:
            raise ValueError("chunk token budgets must be positive")
        if self.child_target_tokens > self.parent_target_tokens:
            raise ValueError("child budget cannot exceed parent budget")


@dataclass(frozen=True)
class ChunkDraft:
    ordinal: int
    kind: ChunkKind
    content: str
    token_count: int
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]
    parent_ordinal: int | None = None


@dataclass(frozen=True)
class ChunkingResult:
    chunks: tuple[ChunkDraft, ...]

    @property
    def parent_count(self) -> int:
        return sum(chunk.kind is ChunkKind.PARENT for chunk in self.chunks)

    @property
    def child_count(self) -> int:
        return sum(chunk.kind is ChunkKind.CHILD for chunk in self.chunks)


def _slice_text(text: str, token_budget: int) -> list[str]:
    remaining = text.strip()
    pieces: list[str] = []
    while remaining:
        if estimate_tokens(remaining) <= token_budget:
            pieces.append(remaining)
            break

        low, high = 1, len(remaining)
        best = 1
        while low <= high:
            middle = (low + high) // 2
            if estimate_tokens(remaining[:middle]) <= token_budget:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        pieces.append(remaining[:best].strip())
        remaining = remaining[best:].lstrip()
    return [piece for piece in pieces if piece]


@dataclass(frozen=True)
class _Block:
    text: str
    token_count: int
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]


def _to_blocks(parsed: ParsedDocument, token_budget: int) -> list[_Block]:
    blocks: list[_Block] = []
    for chunk in parsed.chunks:
        pieces = (
            [chunk.text]
            if chunk.token_count <= token_budget
            else _slice_text(chunk.text, token_budget)
        )
        blocks.extend(
            _Block(
                text=piece,
                token_count=estimate_tokens(piece),
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                heading_path=chunk.heading_path,
            )
            for piece in pieces
        )
    return blocks


class ParentChildChunker:
    def __init__(self, config: ChunkingConfig | None = None) -> None:
        self.config = config or ChunkingConfig()

    def split(self, parsed: ParsedDocument) -> ChunkingResult:
        blocks = _to_blocks(parsed, self.config.parent_target_tokens)
        groups: list[list[_Block]] = []
        current: list[_Block] = []
        current_tokens = 0
        current_heading: tuple[str, ...] | None = None

        for block in blocks:
            heading_changed = (
                current_heading is not None
                and block.heading_path != current_heading
            )
            budget_exceeded = (
                current
                and current_tokens + block.token_count
                > self.config.parent_target_tokens
            )
            if current and (heading_changed or budget_exceeded):
                groups.append(current)
                current = []
                current_tokens = 0
            current.append(block)
            current_tokens += block.token_count
            current_heading = block.heading_path
        if current:
            groups.append(current)

        chunks: list[ChunkDraft] = []
        for group in groups:
            parent_ordinal = len(chunks)
            parent_text = "\n\n".join(block.text for block in group)
            page_values = [
                page
                for block in group
                for page in (block.page_start, block.page_end)
                if page is not None
            ]
            chunks.append(
                ChunkDraft(
                    ordinal=parent_ordinal,
                    kind=ChunkKind.PARENT,
                    content=parent_text,
                    token_count=estimate_tokens(parent_text),
                    page_start=min(page_values) if page_values else None,
                    page_end=max(page_values) if page_values else None,
                    heading_path=group[0].heading_path,
                )
            )

            for block in group:
                pieces = (
                    [block.text]
                    if block.token_count <= self.config.child_target_tokens
                    else _slice_text(block.text, self.config.child_target_tokens)
                )
                for piece in pieces:
                    chunks.append(
                        ChunkDraft(
                            ordinal=len(chunks),
                            kind=ChunkKind.CHILD,
                            content=piece,
                            token_count=estimate_tokens(piece),
                            page_start=block.page_start,
                            page_end=block.page_end,
                            heading_path=block.heading_path,
                            parent_ordinal=parent_ordinal,
                        )
                    )

        return ChunkingResult(chunks=tuple(chunks))

