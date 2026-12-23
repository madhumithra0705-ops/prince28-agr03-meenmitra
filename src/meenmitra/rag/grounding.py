"""Does the answer stay inside its sources? A cheap check that runs on every answer.

For each sentence: which source numbers does it cite, do those sources exist, and do the
sentence's important words appear in at least one of them? No model is called: this is word
overlap, so it catches invented citations and drifting sentences, not every subtle error.
"""

import re
from dataclasses import dataclass, field

REFUSAL = "I don't know based on my documents."
CITE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
STOP = set(
    re.findall(
        r"\S+",
        """a an the is are was were be been being do does did how what when where which who why
    i you he she it we they my your our their me him her us them this that these those to of
    in on for with and or but not no it's its can could should would will shall may might must
    from by as at about into than then so if also only just very more most such there here
    has have had use using used get gets got one two any all each other some""",
    )
)


def words(text: str) -> set[str]:
    """Lowercase content words, with a light stem (parameters -> parameter)."""
    found = set()
    for word in re.findall(r"[a-z0-9_]+", text.lower()):
        if word in STOP or len(word) < 3:
            continue
        found.add(word[:-1] if word.endswith("s") and len(word) > 4 else word)
    return found


def is_refusal(answer: str) -> bool:
    return "i don't know" in answer.lower() or "i do not know" in answer.lower()


@dataclass
class Claim:
    sentence: str
    cited: list[int]
    supported: bool
    support: float  # share of the sentence's words found in its best cited source


@dataclass
class Report:
    claims: list[Claim] = field(default_factory=list)
    unknown: list[int] = field(default_factory=list)  # cited numbers that are not a source
    refused: bool = False

    @property
    def cited(self) -> list[int]:
        """Every valid source number the answer uses, in first-use order."""
        seen: list[int] = []
        for claim in self.claims:
            seen += [n for n in claim.cited if n not in seen and n not in self.unknown]
        return seen

    @property
    def grounded(self) -> bool:
        """A refusal is grounded. Otherwise: something cited, nothing invented, all supported."""
        if self.refused:
            return True
        cited = [claim for claim in self.claims if claim.cited]
        return bool(cited) and not self.unknown and all(claim.supported for claim in cited)

    def summary(self) -> dict:
        return {
            "grounded": self.grounded,
            "sentences": len(self.claims),
            "uncited": sum(not claim.cited for claim in self.claims),
            "unsupported": [c.sentence[:120] for c in self.claims if c.cited and not c.supported],
            "unknown_sources": self.unknown,
        }


def check(answer: str, sources: dict[int, str], threshold: float = 0.5) -> Report:
    """Split the answer into sentences and test every citation against the source it names."""
    report = Report(refused=is_refusal(answer))
    if report.refused:
        return report
    source_words = {number: words(text) for number, text in sources.items()}
    for sentence in (s.strip() for s in SENTENCE.split(answer.strip())):
        if not sentence:
            continue
        cited = [int(n) for group in CITE.findall(sentence) for n in re.split(r"\s*,\s*", group)]
        report.unknown += [n for n in cited if n not in sources and n not in report.unknown]
        mine = words(CITE.sub(" ", sentence))
        support = max(
            (len(mine & source_words[n]) / len(mine) for n in cited if n in sources and mine),
            default=0.0,
        )
        report.claims.append(Claim(sentence, cited, support >= threshold, round(support, 2)))
    return report
