import asyncio

from meenmitra.config import get_settings
from meenmitra.db.session import make_engine, make_sessionmaker
from meenmitra.ingest.embed import build_embedder
from meenmitra.retrieval.retriever import Retriever

QUESTION = "When is the annual fishing ban on Tamil Nadus east coast?"
TARGET_CHUNK_ID = 8681


async def main():
    settings = get_settings()
    engine = make_engine(settings)
    embedder = build_embedder(settings)

    if embedder is None:
        print("ERROR: No embedding API key is configured.")
        await engine.dispose()
        return

    sessions = make_sessionmaker(engine)

    try:
        async with sessions() as session:
            retriever = Retriever(
                session=session,
                embedder=embedder,
                settings=settings,
                memory={},
            )

            hits = await retriever.search(
                QUESTION,
                k=settings.ask_k,
            )

            print("\nQUESTION:", QUESTION)
            print("STRATEGY:", settings.chunk_strategy)
            print("TOP K:", settings.ask_k)
            print("EMBED MODEL:", embedder.model)

            found_target = False

            for rank, hit in enumerate(hits, start=1):
                chunk_id = getattr(hit, "chunk_id", getattr(hit, "id", None))

                print("\n" + "=" * 60)
                print("RANK:", rank)
                print("CHUNK ID:", chunk_id)
                print("DOCUMENT:", hit.document)
                print("PAGE:", hit.page_no, "-", hit.page_end)
                print("SCORE:", hit.score)
                print("KIND:", hit.kind)
                print("HEADINGS:", hit.headings)
                print("TEXT PREVIEW:")
                print(hit.text[:1200])

                if chunk_id == TARGET_CHUNK_ID:
                    found_target = True

            print("\n" + "=" * 60)
            print("ANSWER KEY CHUNK 8681 IN TOP RESULTS:", found_target)

    finally:
        if hasattr(embedder, "aclose"):
            await embedder.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
