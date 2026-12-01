"""Load evaluation questions and score retrieval results."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class Case:
    """One retrieval evaluation question and its expected document matches."""

    question: str
    expect: list[dict[str, Any]]

    @property
    def answerable(self) -> bool:
        return bool(self.expect)


def load_cases(path: str | Path) -> list[Case]:
    """Load evaluation cases from a JSONL file."""
    cases: list[Case] = []

    with Path(path).open(encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue

            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {line_number}") from exc

            if not isinstance(item, dict):
                raise ValueError(f"Expected an object on line {line_number}")

            question = item.get("q", "")
            if not isinstance(question, str):
                raise ValueError(f"Question must be text on line {line_number}")

            if question.strip().lower().startswith("todo:"):
                continue

            expected = item.get("expect", [])
            if not isinstance(expected, list):
                raise ValueError(f"Expected a list on line {line_number}")

            cases.append(Case(question.strip(), expected))

    return cases


def _normalise(value: Any) -> str:
    """Lowercase text and remove punctuation and whitespace."""
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def matches(expected: dict[str, Any], row: dict[str, Any]) -> bool:
    """Check whether a retrieved row matches an expected document and page."""
    document_hint = expected.get("doc")
    if not isinstance(document_hint, str) or not document_hint.strip():
        return False

    hint = _normalise(document_hint)
    searchable = _normalise(
        " ".join(str(row.get(field, "") or "") for field in ("document", "url", "path"))
    )

    if not hint or hint not in searchable:
        return False

    if "page" not in expected:
        return True

    try:
        target_page = int(expected["page"])
        start_page = int(row["page_no"])
        end_page = int(row.get("page_end", start_page))
    except (KeyError, TypeError, ValueError):
        return False

    return start_page <= target_page <= end_page


def first_hit(case: Case, rows: list[dict[str, Any]]) -> int | None:
    """Return the one-based rank of the first expected result, if present."""
    for rank, row in enumerate(rows, start=1):
        if any(matches(expected, row) for expected in case.expect):
            return rank
    return None


def summarise(ranks: list[int | None], k: int = 5) -> dict[str, float]:
    """Calculate hit rate at k and mean reciprocal rank."""
    if not ranks:
        return {"hit": 0.0, "mrr": 0.0}

    hits = sum(rank is not None and rank <= k for rank in ranks)
    reciprocal_ranks = [1 / rank if rank is not None and rank > 0 else 0.0 for rank in ranks]

    return {
        "hit": hits / len(ranks),
        "mrr": round(sum(reciprocal_ranks) / len(ranks), 3),
    }
