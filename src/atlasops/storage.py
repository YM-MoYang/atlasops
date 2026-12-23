"""Content-addressed local object storage used by the Day 4 upload slice."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

SAFE_SEGMENT_CHARACTERS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
)


@dataclass(frozen=True)
class StoredObject:
    relative_path: str
    checksum: str
    size_bytes: int


class ObjectStore(Protocol):
    def put(
        self,
        *,
        tenant_id: str,
        checksum: str,
        filename: str,
        content: bytes,
    ) -> StoredObject: ...

    def get(self, relative_path: str) -> bytes: ...

    def delete(self, relative_path: str) -> None: ...


class LocalObjectStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put(
        self,
        *,
        tenant_id: str,
        checksum: str,
        filename: str,
        content: bytes,
    ) -> StoredObject:
        if not tenant_id or any(
            character not in SAFE_SEGMENT_CHARACTERS for character in tenant_id
        ):
            raise ValueError("tenant_id contains unsafe path characters")

        suffix = Path(filename).suffix.lower()
        target = self.root / tenant_id / checksum[:2] / f"{checksum}{suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.exists():
            if target.read_bytes() != content:
                raise ValueError("content-addressed object hash collision")
        else:
            temporary = target.with_name(f"{target.name}.{uuid4().hex}.tmp")
            try:
                temporary.write_bytes(content)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)

        return StoredObject(
            relative_path=target.relative_to(self.root).as_posix(),
            checksum=checksum,
            size_bytes=len(content),
        )

    def get(self, relative_path: str) -> bytes:
        candidate = (self.root / relative_path).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError("object path escapes the configured storage root")
        if not candidate.is_file():
            raise FileNotFoundError(relative_path)
        return candidate.read_bytes()

    def delete(self, relative_path: str) -> None:
        candidate = (self.root / relative_path).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError("object path escapes the configured storage root")
        candidate.unlink(missing_ok=True)
