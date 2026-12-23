"""POST /v1/ask: an answer from your documents, with page citations, or an honest refusal."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from meenmitra.api.deps import AnswererDep
from meenmitra.api.routes.chat import sse
from meenmitra.db.repository import FILTER_KEY
from meenmitra.ingest.embed import EmbeddingError
from meenmitra.llm.gateway import LLMUnavailable
from meenmitra.rag.answer import Answer

router = APIRouter(tags=["ask"])


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    filters: dict[str, str] = Field(default_factory=dict)
    stream: bool = False


def checked(body: AskRequest) -> AskRequest:
    bad = [key for key in body.filters if not FILTER_KEY.match(key)]
    if bad:
        raise HTTPException(status_code=400, detail=f"Invalid filter name: {bad[0]}")
    return body


@router.post("/ask")
async def ask(body: Annotated[AskRequest, Depends(checked)], answerer: AnswererDep):
    try:
        if not body.stream:
            return (await answerer.ask(body.question, body.filters)).public()
        stream = answerer.stream(body.question, body.filters)
        first = await anext(stream)  # route + retrieval + first piece BEFORE status 200
    except EmbeddingError as exc:
        raise HTTPException(status_code=503, detail=f"The embedding model failed: {exc}") from exc
    except LLMUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"No model could answer: {exc}") from exc

    async def events() -> AsyncIterator[str]:
        item = first
        try:
            while True:
                if isinstance(item, Answer):  # the end: the checked answer and its citations
                    yield sse(item.public(), event="done")
                    return
                yield sse({"delta": item})
                item = await anext(stream)
        except LLMUnavailable as exc:
            yield sse({"detail": str(exc)}, event="error")

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)
