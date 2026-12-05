"""Uploaded document storage by SHA-256 and PDF text extraction (text PDFs only; no OCR)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Protocol

import pymupdf
from sqlalchemy.orm import Session

from backend.db.models import StoredDocument
from backend.observability import span

_SHA = re.compile(r"^[0-9a-f]{64}$")


def pdf_text(data: bytes) -> tuple[str, int]:
    with span("pdf_parse"):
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


class PostgresDocumentStore:
    """Shared by every API replica and worker: the PDF is stored in PostgreSQL by SHA-256 in the
    caller's transaction, so it commits atomically with the run or job that references it.
    Suitable for the 5 MiB invoice cap; an S3-compatible store is the production alternative."""

    def __init__(self, session: Session) -> None:
        self._s = session

    def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        if self._s.get(StoredDocument, sha) is None:
            self._s.add(StoredDocument(sha256=sha, content=data, size_bytes=len(data)))
            self._s.flush()
        return sha

    def get(self, document_id: str) -> bytes | None:
        if not _SHA.match(document_id):
            return None
        row = self._s.get(StoredDocument, document_id)
        return bytes(row.content) if row else None
