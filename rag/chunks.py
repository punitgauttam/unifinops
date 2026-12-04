"""Policy chunk records and loading. Chunks are untrusted text with real provenance."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from backend.config import REPO_ROOT

KNOWLEDGE_DIR = REPO_ROOT / "data" / "knowledge"
FULL_CHUNKS = KNOWLEDGE_DIR / "raw" / "chunks.jsonl"
FIXTURE_CHUNKS = KNOWLEDGE_DIR / "fixtures" / "chunks.jsonl"


class PolicyChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk_id: str
    doc_id: str
    doc_title: str
    source_url: str
    page: int | None = None
    section: str | None = None
    retrieved_on: str
    text: str
    synthetic: bool = False


class PolicyHit(BaseModel):
    chunk: PolicyChunk
    score: float
    vector_rank: int | None = None
    text_rank: int | None = None


def load_chunks(path: Path) -> list[PolicyChunk]:
    with path.open(encoding="utf-8") as handle:
        return [PolicyChunk.model_validate(json.loads(line)) for line in handle if line.strip()]


def default_chunks_path() -> Path:
    """Full downloaded corpus when present (make knowledge), else committed fixtures."""
    return FULL_CHUNKS if FULL_CHUNKS.exists() else FIXTURE_CHUNKS
