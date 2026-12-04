"""Request-scoped dependencies: one DB transaction per request, bearer-token users with roles."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from agents.toolbox import build_registry
from backend.audit import SqlAuditSink
from backend.config import get_settings
from backend.db import models as m
from backend.db.session import get_engine
from backend.documents import FileDocumentStore
from backend.repository.sql_repo import SqlRepository
from backend.services.approvals import Actor
from backend.services.policy_config import load_policy_config
from backend.store import SqlStore
from rag.embedder import get_embedder
from rag.retriever import SqlRetriever
from workflows.common import Deps


def get_session() -> Iterator[Session]:
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


SessionDep = Annotated[Session, Depends(get_session)]


def current_user(
    session: SessionDep, authorization: Annotated[str | None, Header()] = None
) -> Actor:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing bearer token")
    digest = hashlib.sha256(authorization.removeprefix("Bearer ").strip().encode()).hexdigest()
    user = session.scalar(select(m.User).where(m.User.token_sha256 == digest))
    if user is None:
        raise HTTPException(401, "unknown token")
    return Actor(id=user.id, role=user.role)


UserDep = Annotated[Actor, Depends(current_user)]


def require_role(user: Actor, *roles: str) -> None:
    if user.role not in roles:
        raise HTTPException(403, f"role '{user.role}' is not allowed here")


def workflow_deps(session: Session) -> Deps:
    return Deps(
        repo=SqlRepository(session),
        store=SqlStore(session),
        documents=FileDocumentStore(get_settings().document_storage_path),
        retriever=SqlRetriever(session, get_embedder()),
        audit=SqlAuditSink(session),
        cfg=load_policy_config(),
        registry=build_registry(),
    )
