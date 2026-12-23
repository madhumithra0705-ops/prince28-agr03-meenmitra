import asyncio

from sqlalchemy import or_, select

from meenmitra.config import get_settings
from meenmitra.db.models import Chunk, Document
from meenmitra.db.session import make_engine, make_sessionmaker


async def main():
    engine = make_engine(get_settings())
    sessions = make_sessionmaker(engine)

    try:
        async with sessions() as session:
            result = await session.execute(
                select(Chunk, Document)
                .join(Document, Chunk.document_id == Document.id)
                .where(
                    Document.source_url.ilike("%nitiforstates.gov.in%"),
                    or_(
                        Chunk.text.ilike("%April 15%"),
                        Chunk.text.ilike("%June 14%"),
                        Chunk.text.ilike("%61 days%"),
                    ),
                )
                .order_by(Chunk.strategy, Chunk.ordinal)
            )

            matches = result.all()

            if not matches:
                print("No matching chunks found.")

            for chunk, doc in matches:
                print("\n" + "=" * 65)
                print("DOCUMENT:", doc.title)
                print("CHUNK ID:", chunk.id)
                print("STRATEGY:", chunk.strategy)
                print("ORDINAL:", chunk.ordinal)
                print("KIND:", chunk.kind)
                print("PAGE START:", chunk.page_no)
                print("PAGE END:", chunk.page_end)
                print("HEADINGS:", chunk.headings)
                print("TEXT:")
                print(chunk.text)

    finally:
        await engine.dispose()


asyncio.run(main())
