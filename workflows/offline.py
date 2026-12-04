"""Dependencies for running workflows with no database or provider: committed SYNTHETIC dataset,
in-memory store and audit, fixture policy chunks, mocked LLM. Used by tests, evals, and demos."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from agents.llm import LLMClient
from agents.toolbox import build_registry
from backend.audit import InMemoryAuditSink
from backend.config import get_settings
from backend.documents import InMemoryDocumentStore
from backend.repository.json_repo import JsonRepository
from backend.services.policy_config import load_policy_config
from backend.store import InMemoryStore
from rag.chunks import FIXTURE_CHUNKS, PolicyChunk, load_chunks
from rag.embedder import HashingEmbedder
from rag.retriever import InMemoryRetriever
from workflows.common import Deps, default_llm_for

_REPO_CACHE: dict[Path, JsonRepository] = {}


def offline_deps(
    llm_for: Callable[[str], LLMClient] = default_llm_for,
    extra_chunks: Sequence[PolicyChunk] = (),
    data_dir: Path | None = None,
) -> Deps:
    data_dir = data_dir or get_settings().synthetic_data_dir
    if data_dir not in _REPO_CACHE:
        _REPO_CACHE[data_dir] = JsonRepository(data_dir)
    chunks = [*load_chunks(FIXTURE_CHUNKS), *extra_chunks]
    return Deps(
        repo=_REPO_CACHE[data_dir],
        store=InMemoryStore(),
        documents=InMemoryDocumentStore(),
        retriever=InMemoryRetriever(chunks, HashingEmbedder()),
        audit=InMemoryAuditSink(),
        cfg=load_policy_config(),
        registry=build_registry(),
        llm_for=llm_for,
    )
