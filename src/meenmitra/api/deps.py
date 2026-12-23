"""Dependencies: endpoints ask for these instead of building them."""

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from meenmitra.config import Settings
from meenmitra.db.ingest_jobs import IngestRepository
from meenmitra.db.llm_calls import UsageRepository
from meenmitra.db.repository import DocumentRepository
from meenmitra.ingest.embed import Embedder
from meenmitra.llm.gateway import LLMGateway
from meenmitra.rag.answer import Answerer
from meenmitra.retrieval.retriever import Retriever
from meenmitra.workers.queue import Queue


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session per request, closed automatically afterwards."""
    async with request.app.state.sessionmaker() as session:
        yield session


async def get_repo(session: Annotated[AsyncSession, Depends(get_session)]) -> DocumentRepository:
    return DocumentRepository(session)


async def check_db(request: Request) -> bool:
    """Can we run SELECT 1 within 2 seconds?"""
    try:
        async with request.app.state.engine.connect() as conn:
            await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=2)
        return True
    except Exception:
        return False


def get_gateway(request: Request) -> LLMGateway:
    return request.app.state.gateway


async def get_usage_repo(session: Annotated[AsyncSession, Depends(get_session)]) -> UsageRepository:
    return UsageRepository(session)


async def get_ingest_repo(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> IngestRepository:
    return IngestRepository(session)


async def get_queue(request: Request) -> Queue:
    """Connect to Redis on first use, so the API starts (and chats) even when Redis is down."""
    state = request.app.state
    if getattr(state, "queue", None) is None:
        try:
            state.queue = await Queue.connect(state.settings.redis_url)
        except Exception as exc:
            detail = "The job queue (Redis) cannot be reached."
            raise HTTPException(status_code=503, detail=detail) from exc
    return state.queue


def get_manifest(request: Request) -> list[dict]:
    """The newest manifest line per URL: what was downloaded, from where, with which hash."""
    path = request.app.state.settings.manifest_file
    if not path.is_file():
        return []
    latest: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        latest[record["url"]] = record
    return list(latest.values())


def require_admin(request: Request, x_admin_token: Annotated[str, Header()] = "") -> None:
    """Starting an ingestion spends time and money: it needs the token from ADMIN_TOKEN."""
    settings: Settings = request.app.state.settings
    if not settings.admin_token:
        if settings.app_env == "local":
            return  # on your own laptop, no token is fine
        raise HTTPException(status_code=403, detail="Set ADMIN_TOKEN to allow ingestion here.")
    if not secrets.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(status_code=401, detail="Missing or wrong X-Admin-Token header.")


def get_embedder(request: Request) -> Embedder:
    embedder = request.app.state.embedder
    if embedder is None:
        detail = "No embedding model is configured: set GEMINI_API_KEY."
        raise HTTPException(status_code=503, detail=detail)
    return embedder


async def get_retriever(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    embedder: Annotated[Embedder, Depends(get_embedder)],
) -> Retriever:
    state = request.app.state
    return Retriever(session, embedder, state.settings, state.query_vectors)


async def get_answerer(
    request: Request,
    retriever: Annotated[Retriever, Depends(get_retriever)],
    gateway: Annotated[LLMGateway, Depends(get_gateway)],
) -> Answerer:
    return Answerer(gateway, retriever, request.app.state.ask_config)


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
AnswererDep = Annotated[Answerer, Depends(get_answerer)]
RetrieverDep = Annotated[Retriever, Depends(get_retriever)]
IngestRepoDep = Annotated[IngestRepository, Depends(get_ingest_repo)]
QueueDep = Annotated[Queue, Depends(get_queue)]
ManifestDep = Annotated[list[dict], Depends(get_manifest)]
GatewayDep = Annotated[LLMGateway, Depends(get_gateway)]
UsageDep = Annotated[UsageRepository, Depends(get_usage_repo)]
RepoDep = Annotated[DocumentRepository, Depends(get_repo)]
DbCheckDep = Annotated[bool, Depends(check_db)]
