from __future__ import annotations

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from rag.chunks import FIXTURE_CHUNKS, load_chunks
from rag.embedder import HashingEmbedder
from rag.ingest import ingest_chunks
from rag.retriever import InMemoryRetriever, SqlRetriever

pytestmark = pytest.mark.integration


def test_hybrid_sql_retrieval_returns_real_chunks(migrated_engine: Engine) -> None:
    chunks = load_chunks(FIXTURE_CHUNKS)
    emb = HashingEmbedder()
    with Session(migrated_engine) as session:
        assert ingest_chunks(session, chunks, emb) == len(chunks)
        assert ingest_chunks(session, chunks, emb) == len(chunks)  # idempotent upsert
        session.commit()
    query = "competitive bidding required for expenditures of $100,000 or more"
    with Session(migrated_engine) as session:
        retriever = SqlRetriever(session, emb)
        hits = retriever.search(query, k=5)
        assert hits
        assert any(h.vector_rank is not None for h in hits)
        assert any(h.text_rank is not None for h in hits)
        for hit in hits:
            assert retriever.get(hit.chunk.chunk_id) == hit.chunk
        in_memory_top = {h.chunk.chunk_id for h in InMemoryRetriever(chunks, emb).search(query, 5)}
        assert in_memory_top & {h.chunk.chunk_id for h in hits}
