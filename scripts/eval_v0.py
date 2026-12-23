"""Ask your product every question in eval/retrieval_set.jsonl and write EVAL_v0.md.

  uv run python scripts/eval_v0.py                         your API on localhost:8000
  uv run python scripts/eval_v0.py --url https://your-app.onrender.com

Two columns are checked by the script: did the answer cite an expected document, and was
the unanswerable question refused? The last column, Right?, is yours: read every answer.
"""

import argparse
import sys
import time
from pathlib import Path

import httpx

from meenmitra.retrieval.evalset import load_cases, matches


def cell(text: str, size: int = 160) -> str:
    text = " ".join(str(text).split()).replace("|", "/")
    return text[:size] + ("â€¦" if len(text) > size else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--set", default="eval/retrieval_set.jsonl")
    parser.add_argument("--out", default="EVAL_v0.md")
    args = parser.parse_args()
    cases = load_cases(Path(args.set))
    rows, cited_ok, refused_ok, seconds = [], 0, 0, []
    with httpx.Client(base_url=args.url.rstrip("/"), timeout=90) as client:
        for number, case in enumerate(cases, start=1):
            started = time.perf_counter()
            r = client.post("/v1/ask", json={"question": case.question})
            seconds.append(time.perf_counter() - started)
            if r.status_code != 200:
                print(f"Q{number}: HTTP {r.status_code} {r.text[:200]}", file=sys.stderr)
                return 1
            body = r.json()
            places = [
                {
                    "document": c["document"],
                    "url": c["url"],
                    "path": c["url"],
                    "page_no": c["page"],
                    "page_end": c["page"],
                }
                for c in body["citations"]
            ]
            if case.answerable:
                good = any(matches(e, p) for e in case.expect for p in places)
                check = "yes" if good else ("refused" if body["refused"] else "no")
                cited_ok += good
            else:
                good = body["refused"]
                check = "refused âœ“" if good else "ANSWERED âœ—"
                refused_ok += good
            sources = "; ".join(
                f"[{c['source']}] {c['document']} p.{c['page']}" for c in body["citations"]
            )
            answer, sources = cell(body["answer"], 2000), cell(sources, 120) or "-"
            rows.append(
                f"| {number} | {cell(case.question, 80)} | {answer} | {sources} | {check} | ___ |"
            )
            print(f"Q{number} {check:<10} {seconds[-1]:.1f}s  {case.question[:60]}")
    answerable = sum(case.answerable for case in cases)
    head = [
        "# EVAL v0: my questions, my product's answers",
        "",
        f"Asked {args.url} on {time.strftime('%Y-%m-%d %H:%M')}. "
        f"Cited an expected document: {cited_ok} of {answerable}. "
        f"Unanswerable refused: {refused_ok} of {len(cases) - answerable}. "
        f"Slowest answer: {max(seconds):.1f} s.",
        "",
        "Right? is mine to fill: R = right and complete, P = partly, W = wrong, "
        "C = correct refusal.",
        "",
        "| # | Question | Answer | Sources | Expected source cited? | Right? |",
        "|---|---|---|---|---|---|",
    ]
    Path(args.out).write_text("\n".join(head + rows) + "\n", encoding="utf-8")
    print(f"\nWritten to {args.out}. Now read every answer and fill the Right? column.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
