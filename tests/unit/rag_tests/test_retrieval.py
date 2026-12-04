from __future__ import annotations

import json

from rag.chunks import FIXTURE_CHUNKS, KNOWLEDGE_DIR, PolicyChunk, load_chunks
from rag.embedder import EMBEDDING_DIM, HashingEmbedder
from rag.retriever import InMemoryRetriever, rrf_fuse

CHUNKS = load_chunks(FIXTURE_CHUNKS)


def test_fixtures_have_real_provenance() -> None:
    manifest = json.loads((KNOWLEDGE_DIR / "manifest.json").read_text("utf-8"))
    sources = {s["doc_id"]: s for s in manifest["sources"] if s["status"] == "ok"}
    assert len(CHUNKS) == manifest["fixture_chunks"] >= 20
    for chunk in CHUNKS:
        assert chunk.synthetic is False
        assert chunk.source_url == sources[chunk.doc_id]["url"]
        assert chunk.retrieved_on == sources[chunk.doc_id]["retrieved_on"]
        assert (chunk.page is not None) or (chunk.section is not None)


def test_hashing_embedder_is_deterministic_and_normalized() -> None:
    emb = HashingEmbedder()
    a, b = emb.embed(["competitive bid threshold"]), emb.embed(["competitive bid threshold"])
    assert a == b and len(a[0]) == EMBEDDING_DIM
    assert abs(sum(x * x for x in a[0]) - 1.0) < 1e-5


def test_rrf_rewards_agreement() -> None:
    fused = rrf_fuse(["a", "b", "c"], ["b", "d"], k=3)
    assert fused[0][0] == "b"


def test_bid_threshold_query_finds_bus43_competition_text() -> None:
    hits = InMemoryRetriever(CHUNKS, HashingEmbedder()).search(
        "competitive bidding required for expenditures of $100,000 or more", k=5
    )
    assert hits and all(h.chunk.chunk_id for h in hits)
    assert any(h.chunk.doc_id == "bfb-bus-43" and "100,000" in h.chunk.text for h in hits[:3])


def test_get_returns_only_known_chunks() -> None:
    retriever = InMemoryRetriever(CHUNKS, HashingEmbedder())
    assert retriever.get(CHUNKS[0].chunk_id) == CHUNKS[0]
    assert retriever.get("bfb-bus-43:p999:c1") is None


def test_empty_index_returns_nothing() -> None:
    assert InMemoryRetriever([], HashingEmbedder()).search("anything") == []


def test_chunk_model_rejects_missing_provenance() -> None:
    import pydantic
    import pytest

    with pytest.raises(pydantic.ValidationError):
        PolicyChunk.model_validate({"chunk_id": "x", "text": "y"})
