"""Basic Markdown, text, and text-layer PDF parsing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
MEDIA_TYPES_BY_SUFFIX = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".pdf": "application/pdf",
}


class ParseError(ValueError):
    """Raised when a supported document cannot be parsed."""


class UnsupportedFileType(ParseError):
    """Raised when a file extension is outside the Day 4 scope."""


@dataclass(frozen=True)
class ParsedChunk:
    ordinal: int
    text: str
    token_count: int
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]


@dataclass(frozen=True)
class ParsedDocument:
    media_type: str
    chunks: tuple[ParsedChunk, ...]


def estimate_tokens(text: str) -> int:
    """Estimate mixed Chinese/English tokens without loading a tokenizer."""

    cjk_characters = sum(
        1
        for character in text
        if "\u3400" <= character <= "\u4dbf" or "\u4e00" <= character <= "\u9fff"
    )
    other_characters = len(text) - cjk_characters
    return max(1, cjk_characters + (other_characters + 3) // 4)


def _split_paragraphs(text: str) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    return [
        paragraph.strip() for paragraph in re.split(r"\n\s*\n", normalized) if paragraph.strip()
    ]


def _decode_text(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ParseError("text documents must use UTF-8 encoding") from error


def _parse_markdown(content: bytes) -> ParsedDocument:
    text = _decode_text(content)
    heading_stack: list[tuple[int, str]] = []
    current_lines: list[str] = []
    sections: list[tuple[str, tuple[str, ...]]] = []

    def flush_section() -> None:
        section_text = "\n".join(current_lines).strip()
        if section_text:
            sections.append(
                (
                    section_text,
                    tuple(title for _, title in heading_stack),
                )
            )
        current_lines.clear()

    for line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        heading = HEADING_PATTERN.match(line)
        if heading:
            flush_section()
            level = len(heading.group(1))
            title = heading.group(2).strip()
            heading_stack = [existing for existing in heading_stack if existing[0] < level]
            heading_stack.append((level, title))
        elif not line.strip():
            flush_section()
        else:
            current_lines.append(line.strip())
    flush_section()

    chunks = tuple(
        ParsedChunk(
            ordinal=ordinal,
            text=section_text,
            token_count=estimate_tokens(section_text),
            page_start=None,
            page_end=None,
            heading_path=heading_path,
        )
        for ordinal, (section_text, heading_path) in enumerate(sections)
    )
    if not chunks:
        raise ParseError("document contains no extractable text")
    return ParsedDocument(media_type="text/markdown", chunks=chunks)


def _parse_text(content: bytes) -> ParsedDocument:
    paragraphs = _split_paragraphs(_decode_text(content))
    if not paragraphs:
        raise ParseError("document contains no extractable text")
    return ParsedDocument(
        media_type="text/plain",
        chunks=tuple(
            ParsedChunk(
                ordinal=ordinal,
                text=paragraph,
                token_count=estimate_tokens(paragraph),
                page_start=None,
                page_end=None,
                heading_path=(),
            )
            for ordinal, paragraph in enumerate(paragraphs)
        ),
    )


def _parse_pdf(content: bytes) -> ParsedDocument:
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted and reader.decrypt("") == 0:
            raise ParseError("encrypted PDFs are not supported")
    except ParseError:
        raise
    except Exception as error:
        raise ParseError("PDF file is invalid or unreadable") from error

    chunks: list[ParsedChunk] = []
    for page_number, page in enumerate(reader.pages, start=1):
        try:
            page_text = page.extract_text() or ""
        except Exception as error:
            raise ParseError(f"PDF page {page_number} could not be parsed") from error
        for paragraph in _split_paragraphs(page_text):
            chunks.append(
                ParsedChunk(
                    ordinal=len(chunks),
                    text=paragraph,
                    token_count=estimate_tokens(paragraph),
                    page_start=page_number,
                    page_end=page_number,
                    heading_path=(),
                )
            )

    if not chunks:
        raise ParseError("PDF contains no extractable text; OCR is not supported")
    return ParsedDocument(media_type="application/pdf", chunks=tuple(chunks))


def parse_document(filename: str, content: bytes) -> ParsedDocument:
    suffix = Path(filename).suffix.lower()
    if suffix in {".md", ".markdown"}:
        return _parse_markdown(content)
    if suffix == ".txt":
        return _parse_text(content)
    if suffix == ".pdf":
        return _parse_pdf(content)
    raise UnsupportedFileType(f"unsupported file type: {suffix or 'no extension'}")


def detect_media_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    media_type = MEDIA_TYPES_BY_SUFFIX.get(suffix)
    if media_type is None:
        raise UnsupportedFileType(
            f"unsupported file type: {suffix or 'no extension'}"
        )
    return media_type
