"""Embed and upsert policy chunks into PostgreSQL. Usage: python -m rag.ingest [--source PATH]"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.orm import Session

from backend.db import models as m
from backend.db.session import session_scope
from rag.chunks import PolicyChunk, default_chunks_path, load_chunks
from rag.embedder import Embedder, get_embedder


def ingest_chunks(session: Session, chunks: Sequence[PolicyChunk], embedder: Embedder) -> int:
    ids = [c.chunk_id for c in chunks]
    session.execute(delete(m.PolicyChunkRow).where(m.PolicyChunkRow.chunk_id.in_(ids)))
    vectors = embedder.embed([c.text for c in chunks])
    session.add_all(
        m.PolicyChunkRow(
            chunk_id=c.chunk_id,
            doc_id=c.doc_id,
            doc_title=c.doc_title,
            source_url=c.source_url,
            page=c.page,
            section=c.section,
            retrieved_on=dt.date.fromisoformat(c.retrieved_on),
            text=c.text,
            content_sha256=hashlib.sha256(c.text.encode()).hexdigest(),
            embedder=embedder.name,
            embedding=vec,
            synthetic=c.synthetic,
        )
        for c, vec in zip(chunks, vectors, strict=True)
    )
    session.flush()
    return len(chunks)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=None)
    args = parser.parse_args()
    source = args.source or default_chunks_path()
    with session_scope() as session:
        count = ingest_chunks(session, load_chunks(source), get_embedder())
    print(f"Ingested {count} policy chunks from {source}")


if __name__ == "__main__":
    main()
