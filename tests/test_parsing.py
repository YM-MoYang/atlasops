from __future__ import annotations

import pytest

from atlasops.parsing import ParseError, UnsupportedFileType, parse_document


def build_text_pdf(*pages: str) -> bytes:
    objects: list[bytes] = []
    page_object_numbers = [4 + index * 2 for index in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{number} 0 R" for number in page_object_numbers)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    )

    for index, page_text in enumerate(pages):
        escaped = page_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode()
        content_number = page_object_numbers[index] + 1
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> "
                f"/Contents {content_number} 0 R >>"
            ).encode()
        )
        objects.append(
            f"<< /Length {len(content)} >>\nstream\n".encode()
            + content
            + b"\nendstream"
        )

    prefix = b"%PDF-1.4\n"
    body = bytearray()
    offsets = [0]
    for number, value in enumerate(objects, start=1):
        offsets.append(len(prefix) + len(body))
        body.extend(f"{number} 0 obj\n".encode())
        body.extend(value)
        body.extend(b"\nendobj\n")

    xref_offset = len(prefix) + len(body)
    xref = [f"xref\n0 {len(objects) + 1}\n".encode(), b"0000000000 65535 f \n"]
    xref.extend(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:])
    trailer = (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode()
    return prefix + bytes(body) + b"".join(xref) + trailer


def test_markdown_preserves_heading_path() -> None:
    content = (
        b"# Payment Runbook\n\n"
        b"Page the on-call SRE.\n\n"
        b"## Rollback\n\n"
        b"Restore the previous release."
    )

    parsed = parse_document("runbook.md", content)

    assert parsed.media_type == "text/markdown"
    assert [chunk.text for chunk in parsed.chunks] == [
        "Page the on-call SRE.",
        "Restore the previous release.",
    ]
    assert parsed.chunks[0].heading_path == ("Payment Runbook",)
    assert parsed.chunks[1].heading_path == ("Payment Runbook", "Rollback")
    assert all(chunk.page_start is None for chunk in parsed.chunks)


def test_text_is_split_into_paragraph_chunks() -> None:
    parsed = parse_document(
        "policy.txt",
        b"Rotate production tokens every 30 days.\n\nKeep a 24 hour overlap.",
    )

    assert parsed.media_type == "text/plain"
    assert len(parsed.chunks) == 2
    assert parsed.chunks[0].ordinal == 0
    assert parsed.chunks[1].ordinal == 1
    assert all(chunk.token_count > 0 for chunk in parsed.chunks)


def test_pdf_preserves_page_numbers() -> None:
    pdf = build_text_pdf(
        "Payments return 502 errors.",
        "Rollback the previous release.",
    )

    parsed = parse_document("runbook.pdf", pdf)

    assert parsed.media_type == "application/pdf"
    assert len(parsed.chunks) == 2
    assert parsed.chunks[0].page_start == 1
    assert parsed.chunks[1].page_end == 2
    assert "Rollback" in parsed.chunks[1].text


def test_unsupported_extension_is_rejected() -> None:
    with pytest.raises(UnsupportedFileType, match="unsupported file type"):
        parse_document("archive.docx", b"not supported")


def test_invalid_utf8_is_rejected() -> None:
    with pytest.raises(ParseError, match="UTF-8"):
        parse_document("policy.txt", b"\xff\xfe")

