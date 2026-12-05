"""Hybrid retrieval: vector similarity plus full-text, fused with reciprocal rank fusion (RRF)."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from typing import Protocol

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db import models as m
from backend.observability import RAG_CHUNKS, span
from rag.chunks import PolicyChunk, PolicyHit
from rag.embedder import Embedder

RRF_K = 60
CANDIDATES = 20
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by for from has in is it of on or that the to was were will with".split()
)


class Retriever(Protocol):
    def search(self, query: str, k: int = 5) -> list[PolicyHit]: ...
    def get(self, chunk_id: str) -> PolicyChunk | None: ...


def rrf_fuse(
    vector_ids: Sequence[str], text_ids: Sequence[str], k: int
) -> list[tuple[str, float, int | None, int | None]]:
    scores: dict[str, float] = {}
    for rank, cid in enumerate(vector_ids, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
    for rank, cid in enumerate(text_ids, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
    vrank = {cid: i for i, cid in enumerate(vector_ids, start=1)}
    trank = {cid: i for i, cid in enumerate(text_ids, start=1)}
    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
    return [(cid, score, vrank.get(cid), trank.get(cid)) for cid, score in ordered]


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


class InMemoryRetriever:
    """Same fusion as the SQL retriever; keyword side is a small BM25. For tests and offline evals."""

    def __init__(self, chunks: Sequence[PolicyChunk], embedder: Embedder) -> None:
        self._chunks = {c.chunk_id: c for c in chunks}
        self._ids = list(self._chunks)
        self._embedder = embedder
        vectors = embedder.embed([c.text for c in chunks])
        self._matrix = np.array(vectors, dtype=np.float32).reshape(len(vectors), embedder.dim)
        self._docs = [Counter(_tokens(c.text)) for c in chunks]
        self._avg_len = sum(sum(d.values()) for d in self._docs) / max(len(self._docs), 1)
        df: Counter[str] = Counter()
        for doc in self._docs:
            df.update(doc.keys())
        n = len(self._docs)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def _bm25(self, query: str) -> list[str]:
        terms = _tokens(query)
        scored = []
        for cid, doc in zip(self._ids, self._docs, strict=True):
            length = sum(doc.values())
            score = 0.0
            for t in terms:
                tf = doc.get(t, 0)
                if tf:
                    score += (
                        self._idf[t]
                        * tf
                        * 2.2
                        / (tf + 1.2 * (0.25 + 0.75 * length / self._avg_len))
                    )
            if score > 0:
                scored.append((score, cid))
        return [cid for _, cid in sorted(scored, key=lambda x: (-x[0], x[1]))[:CANDIDATES]]

    def search(self, query: str, k: int = 5) -> list[PolicyHit]:
        if not self._ids:
            return []
        qvec = np.array(self._embedder.embed([query])[0], dtype=np.float32)
        sims = self._matrix @ qvec
        order = [i for i in np.argsort(-sims, kind="stable")[:CANDIDATES] if sims[i] > 0]
        vector_ids = [self._ids[i] for i in order]
        fused = rrf_fuse(vector_ids, self._bm25(query), k)
        return [
            PolicyHit(chunk=self._chunks[cid], score=s, vector_rank=v, text_rank=t)
            for cid, s, v, t in fused
        ]

    def get(self, chunk_id: str) -> PolicyChunk | None:
        return self._chunks.get(chunk_id)


def _row_to_chunk(row: m.PolicyChunkRow) -> PolicyChunk:
    return PolicyChunk(
        chunk_id=row.chunk_id,
        doc_id=row.doc_id,
        doc_title=row.doc_title,
        source_url=row.source_url,
        page=row.page,
        section=row.section,
        retrieved_on=row.retrieved_on.isoformat(),
        text=row.text,
        synthetic=row.synthetic,
    )


class SqlRetriever:
    """pgvector cosine distance plus PostgreSQL full-text search (websearch_to_tsquery)."""

    def __init__(self, session: Session, embedder: Embedder) -> None:
        self._s, self._embedder = session, embedder

    def search(self, query: str, k: int = 5) -> list[PolicyHit]:
        with span("rag_retrieve"):
            hits = self._search(query, k)
        RAG_CHUNKS.observe(len(hits))
        return hits

    def _search(self, query: str, k: int) -> list[PolicyHit]:
        with span("rag_embed", self._embedder.name.split(":")[0]):
            qvec = self._embedder.embed([query])[0]
        with span("rag_vector_query"):
            vector_ids = list(
                self._s.scalars(
                    select(m.PolicyChunkRow.chunk_id)
                    .order_by(
                        m.PolicyChunkRow.embedding.cosine_distance(qvec), m.PolicyChunkRow.chunk_id
                    )
                    .limit(CANDIDATES)
                )
            )
        tsq = func.websearch_to_tsquery("english", query)
        with span("rag_fulltext_query"):
            text_ids = list(
                self._s.scalars(
                    select(m.PolicyChunkRow.chunk_id)
                    .where(m.PolicyChunkRow.tsv.op("@@")(tsq))
                    .order_by(
                        func.ts_rank_cd(m.PolicyChunkRow.tsv, tsq).desc(),
                        m.PolicyChunkRow.chunk_id,
                    )
                    .limit(CANDIDATES)
                )
            )
        fused = rrf_fuse(vector_ids, text_ids, k)
        rows = {
            r.chunk_id: r
            for r in self._s.scalars(
                select(m.PolicyChunkRow).where(m.PolicyChunkRow.chunk_id.in_([f[0] for f in fused]))
            )
        }
        return [
            PolicyHit(chunk=_row_to_chunk(rows[cid]), score=s, vector_rank=v, text_rank=t)
            for cid, s, v, t in fused
        ]

    def get(self, chunk_id: str) -> PolicyChunk | None:
        row = self._s.get(m.PolicyChunkRow, chunk_id)
        return _row_to_chunk(row) if row else None
