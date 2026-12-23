"""The whole answer flow over a real Postgres: pgvector finds the page, the answer cites it."""

import pytest

from meenmitra.config import Settings
from meenmitra.db.chunks import ChunkRepository
from meenmitra.db.models import Document, EmbeddingCache, Page
from meenmitra.db.session import make_engine, make_sessionmaker
from meenmitra.ingest.chunk import chunk_pages
from meenmitra.ingest.embed import FakeEmbedder, embed_chunks
from meenmitra.llm.gateway import FakeLLM, LLMGateway
from meenmitra.rag.answer import Answerer, AskConfig
from meenmitra.retrieval.retriever import Retriever
from meenmitra.retrieval.vector import index_embeddings

PAGES = [
    "# Fees\n\nThe late fee is 500 rupees after the due date.",
    "# Refunds\n\nRefunds are paid within 30 days of a written request.",
]


@pytest.fixture
async def answerer(database_url):
    settings = Settings(app_env="ci", database_url=database_url, _env_file=None)
    engine = make_engine(settings)
    fake, llm = FakeEmbedder(dims=768), FakeLLM()

    async with make_sessionmaker(engine)() as session:
        for table in (Document, EmbeddingCache):
            await session.execute(table.__table__.delete())

        document = Document(
            external_id="f-" + "d" * 20,
            title="Fee rules 2024",
            doc_type="text",
            sha256="d" * 64,
            document_metadata={},
            pages=[
                Page(page_number=n, content=t, headings=[]) for n, t in enumerate(PAGES, start=1)
            ],
        )

        session.add(document)
        await session.commit()

        repo = ChunkRepository(session)
        await repo.replace(
            document,
            "structure",
            chunk_pages(await repo.pages(document.id)),
        )
        await embed_chunks(session, fake, "structure")
        await index_embeddings(session, fake.model, fake.dims, "structure")

        retriever = Retriever(session, fake, settings, {})
        config = AskConfig(
            prompt="Answer only from the sources.",
            version="answer_v1",
            k=2,
        )

        yield Answerer(LLMGateway([llm]), retriever, config), llm

    await engine.dispose()


async def test_the_answer_cites_the_page_that_holds_the_fact(answerer):
    flow, llm = answerer
    llm.script = ["Refunds are paid within 30 days of a written request [1]."]

    answer = await flow.ask("When are refunds paid?")

    assert not answer.refused and answer.citations[0]["page"] == 2
    assert answer.citations[0]["document"] == "Fee rules 2024"
    assert (
        '<source id="1" document="Fee rules 2024" page="2"' in llm.seen[0]["messages"][1]["content"]
    )


async def test_a_question_far_from_every_page_is_refused_without_the_model(answerer):
    flow, llm = answerer
    flow.config.min_score = 0.5

    answer = await flow.ask("Which cricket team won yesterday?")

    assert answer.refused and answer.reason == "no_match" and llm.calls == 0
