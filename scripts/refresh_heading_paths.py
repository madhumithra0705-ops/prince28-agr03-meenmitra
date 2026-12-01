"""Refresh stored pages from downloaded files; dry-run unless --apply is used."""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import delete, select

from meenmitra.config import get_settings
from meenmitra.db.models import Document, Page
from meenmitra.db.session import make_engine, make_sessionmaker
from meenmitra.ingest.parse import parse_file
from meenmitra.ingest.store import document_id

MANIFEST = Path("data/manifest.jsonl")


def load_records() -> list[dict]:
    latest = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        latest[record["url"]] = record

    records = [
        record
        for record in latest.values()
        if record.get("status") == "downloaded" and Path(record["path"]).is_file()
    ]

    unique = {}
    for record in records:
        unique.setdefault(record["sha256"], record)
    return list(unique.values())


async def main(apply: bool) -> None:
    records = load_records()
    engine = make_engine(get_settings())

    try:
        async with make_sessionmaker(engine)() as session:
            documents = list(
                await session.scalars(select(Document).where(Document.doc_type != "record"))
            )
            by_id = {document.id: document for document in documents}
            matched = [record for record in records if document_id(record["sha256"]) in by_id]

            print("MODE:", "APPLY - DATABASE WRITES" if apply else "DRY RUN")
            print(f"Existing documents: {len(documents)}")
            print(f"Matched documents: {len(matched)}")

            if len(matched) != len(documents):
                raise RuntimeError(
                    "Not every existing document has a matching local file. "
                    "No page refresh started."
                )

            parsed_count = 0
            page_count = 0

            for number, record in enumerate(matched, start=1):
                document = by_id[document_id(record["sha256"])]
                parsed = parse_file(Path(record["path"]))

                if not parsed.pages:
                    raise RuntimeError(f"No pages parsed: {record['path']}")

                if any(not page.headings for page in parsed.pages):
                    raise RuntimeError(f"Empty heading path found: {record['path']}")

                parsed_count += 1
                page_count += len(parsed.pages)

                if apply:
                    try:
                        await session.execute(delete(Page).where(Page.document_id == document.id))
                        await session.flush()

                        session.add_all(
                            Page(
                                document_id=document.id,
                                page_number=page.page_no,
                                content=page.text,
                                headings=page.headings,
                            )
                            for page in parsed.pages
                        )

                        metadata = dict(document.document_metadata or {})
                        metadata.update(
                            {
                                "parser": parsed.parser,
                                "pages": len(parsed.pages),
                                "tables": sum(page.tables for page in parsed.pages),
                                "chars": sum(len(page.text) for page in parsed.pages),
                            }
                        )
                        document.document_metadata = metadata
                        await session.commit()

                    except Exception:
                        await session.rollback()
                        raise

                if number % 25 == 0:
                    print(f"Processed {number}/{len(matched)} documents")

            print(f"Documents parsed: {parsed_count}")
            print(f"Pages checked/refreshed: {page_count}")
            print("Empty heading paths: 0")
            if apply:
                print("Page refresh complete.")
            else:
                print("No database writes made. Add --apply to refresh pages.")

    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Refresh existing page rows in the configured database",
    )
    asyncio.run(main(parser.parse_args().apply))
