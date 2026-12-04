"""Uploaded document storage by SHA-256 and PDF text extraction (text PDFs only; no OCR)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Protocol

import pymupdf

_SHA = re.compile(r"^[0-9a-f]{64}$")


def pdf_text(data: bytes) -> tuple[str, int]:
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        return "\n".join(doc[i].get_text() for i in range(doc.page_count)), doc.page_count
    finally:
        doc.close()


class DocumentStore(Protocol):
    def put(self, data: bytes) -> str: ...
    def get(self, document_id: str) -> bytes | None: ...


class InMemoryDocumentStore:
    def __init__(self) -> None:
        self._docs: dict[str, bytes] = {}

    def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self._docs[sha] = data
        return sha

    def get(self, document_id: str) -> bytes | None:
        return self._docs.get(document_id)


class FileDocumentStore:
    """Files are named by their SHA-256; ids that are not a hex digest are refused (no traversal)."""

    def __init__(self, root: Path) -> None:
        self._root = root
        root.mkdir(parents=True, exist_ok=True)

    def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        path = self._root / f"{sha}.pdf"
        if not path.exists():
            path.write_bytes(data)
        return sha

    def get(self, document_id: str) -> bytes | None:
        if not _SHA.match(document_id):
            return None
        path = self._root / f"{document_id}.pdf"
        return path.read_bytes() if path.exists() else None
