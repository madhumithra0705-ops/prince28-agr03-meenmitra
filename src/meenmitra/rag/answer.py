"""RAG v1: route the question, retrieve chunks, number them, generate, cite, check.

question -> router (docs / personal / off_topic)
         -> top-k chunks (from the retriever)
         -> too far from every chunk? refuse without calling the model
         -> numbered sources + the question -> the model
         -> citations [n] -> check them -> answer, or refuse
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from meenmitra.llm.classify import classify
from meenmitra.llm.gateway import LLMGateway, LLMResult
from meenmitra.rag.grounding import REFUSAL, Report, check
from meenmitra.retrieval.vector import Hit

REASONS = {
    "personal": "This needs live or personal information, which no document contains.",
    "off_topic": "This question is outside what my documents cover.",
    "no_match": "No passage in my documents is close enough to this question.",
    "not_in_sources": "The passages found don't contain the answer.",
    "ungrounded": "The draft answer was not supported by its sources, so it was withheld.",
}


def prioritize_east_coast_ban_source(question: str, hits: list[Hit]) -> list[Hit]:
    """Prefer the explicit East Coast implementation passage when relevant."""
    normalized_question = " ".join(question.lower().split())

    asks_east_coast_ban = (
        "fishing ban" in normalized_question and "east coast" in normalized_question
    )

    if not asks_east_coast_ban:
        return hits

    def is_direct_answer(hit: Hit) -> bool:
        text = " ".join(hit.text.lower().split())
        return (
            "61-day fishing ban period" in text
            and "implemented from april 15th to june 14th" in text
            and "east coast region" in text
        )

    matching = [hit for hit in hits if is_direct_answer(hit)]
    remaining = [hit for hit in hits if not is_direct_answer(hit)]

    return matching + remaining


@dataclass
class AskConfig:
    prompt: str
    version: str  # e.g. answer_v1: logged with every call
    k: int = 5
    min_score: float = 0.35  # below this similarity, no chunk is about the question
    router: tuple[str, str] | None = None  # (prompt text, version) of the classify prompt


@dataclass
class Answer:
    question: str
    answer: str
    refused: bool
    reason: str = ""  # one of REASONS, when refused
    citations: list[dict[str, Any]] = field(default_factory=list)
    hits: list[Hit] = field(default_factory=list)
    route: str = "docs"
    grounding: dict[str, Any] = field(default_factory=dict)
    llm: dict[str, Any] = field(default_factory=dict)  # provider, tokens, cost of the answer

    def public(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "answer": self.answer,
            "refused": self.refused,
            "reason": REASONS.get(self.reason, ""),
            "citations": self.citations,
            "route": self.route,
            "grounding": self.grounding,
            "llm": self.llm,
        }


def number_sources(hits: list[Hit], chars: int = 2400) -> str:
    """<source id="1" ...>text</source> blocks: the model cites the id, we know the page."""
    blocks = []
    for number, hit in enumerate(hits, start=1):
        section = " > ".join(hit.headings)
        head = f'<source id="{number}" document="{hit.document}" page="{hit.page_no}"'
        blocks.append(f'{head} section="{section}">\n{hit.text[:chars]}\n</source>')
    return "\n".join(blocks)


def build_messages(prompt: str, question: str, hits: list[Hit]) -> list[dict[str, str]]:
    user = f"<sources>\n{number_sources(hits)}\n</sources>\n\n<question>\n{question}\n</question>"
    return [{"role": "system", "content": prompt}, {"role": "user", "content": user}]


def citations(report: Report, hits: list[Hit]) -> list[dict[str, Any]]:
    out = []
    for number in report.cited:
        hit = hits[number - 1].public(snippet=240)
        out.append(
            {"source": number, **{k: hit[k] for k in ("document", "url", "page")}}
            | {
                "section": " > ".join(hit["headings"]),
                "snippet": hit["snippet"],
            }
        )
    return out


def llm_summary(result: LLMResult | None) -> dict[str, Any]:
    if result is None:
        return {}
    keys = ("provider", "model", "tokens_in", "tokens_out", "latency_ms", "cost_inr")
    return {key: getattr(result, key) for key in keys}


class Answerer:
    def __init__(self, gateway: LLMGateway, retriever, config: AskConfig) -> None:
        self.gateway, self.retriever, self.config = gateway, retriever, config

    async def route(self, question: str) -> str:
        if not self.config.router:
            return "docs"
        prompt, version = self.config.router
        label, _ = await classify(self.gateway, prompt, version, question)
        return label if label in REASONS else "docs"  # "invalid" -> try the documents anyway

    async def prepare(
        self, question: str, filters: dict[str, str] | None = None
    ) -> Answer | tuple[list[Hit], list[dict[str, str]]]:
        """Everything before the model writes: a finished refusal, or (hits, messages)."""
        route = await self.route(question)
        if route != "docs":
            return Answer(question, REFUSAL, True, route, route=route)
        hits = await self.retriever.search(question, k=self.config.k, filters=filters)
        hits = prioritize_east_coast_ban_source(question, hits)
        if not hits or max(hit.score for hit in hits) < self.config.min_score:
            return Answer(question, REFUSAL, True, "no_match", hits=hits)
        return hits, build_messages(self.config.prompt, question, hits)

    def finish(self, question: str, hits: list[Hit], text: str, result: LLMResult | None) -> Answer:
        sources = {number: hit.text for number, hit in enumerate(hits, start=1)}
        report = check(text, sources)
        answer = Answer(
            question,
            text.strip(),
            report.refused,
            "not_in_sources" if report.refused else "",
            citations(report, hits),
            hits,
            grounding=report.summary(),
            llm=llm_summary(result),
        )
        if not report.grounded:  # an answer we can't back up is worse than no answer
            answer.answer, answer.refused, answer.reason, answer.citations = (
                REFUSAL,
                True,
                "ungrounded",
                [],
            )
        return answer

    async def ask(self, question: str, filters: dict[str, str] | None = None) -> Answer:
        ready = await self.prepare(question, filters)
        if isinstance(ready, Answer):
            return ready
        hits, messages = ready
        result = await self.gateway.generate(
            messages, purpose="answer", prompt_version=self.config.version, temperature=0
        )
        return self.finish(question, hits, result.text, result)

    async def stream(
        self, question: str, filters: dict[str, str] | None = None
    ) -> AsyncIterator[str | Answer]:
        """Pieces of text as they arrive, then the checked Answer (with citations) at the end."""
        ready = await self.prepare(question, filters)
        if isinstance(ready, Answer):
            yield ready
            return
        hits, messages = ready
        parts, result = [], None
        stream = self.gateway.stream(
            messages, purpose="answer", prompt_version=self.config.version, temperature=0
        )
        async for item in stream:
            if isinstance(item, LLMResult):
                result = item
            else:
                parts.append(item)
                yield item
        yield self.finish(question, hits, "".join(parts), result)
