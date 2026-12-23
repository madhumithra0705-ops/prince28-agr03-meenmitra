"""The citation checker: pure Python, so every rule gets a test."""

from meenmitra.rag.grounding import REFUSAL, check, words

SOURCES = {
    1: "Path parameters are declared with curly braces in the path, like /items/{item_id}.",
    2: "Query parameters are function parameters that are not part of the path.",
}


def test_a_supported_answer_with_real_citations_is_grounded():
    answer = (
        "Path parameters are declared with curly braces in the path [1]. "
        "Function parameters that are not part of the path are query parameters [2]."
    )
    report = check(answer, SOURCES)
    assert report.grounded and report.cited == [1, 2] and not report.unknown
    assert [claim.supported for claim in report.claims] == [True, True]


def test_an_invented_source_number_is_caught():
    report = check("Path parameters use curly braces [3].", SOURCES)
    assert report.unknown == [3] and not report.grounded and report.cited == []


def test_a_sentence_that_drifts_from_its_source_is_unsupported():
    report = check("Path parameters were added in FastAPI 0.95 by the core team [1].", SOURCES)
    assert not report.claims[0].supported and not report.grounded
    assert report.summary()["unsupported"] == [report.claims[0].sentence]


def test_an_answer_without_any_citation_is_not_grounded():
    report = check("Path parameters are declared with curly braces.", SOURCES)
    assert not report.grounded and report.summary()["uncited"] == 1


def test_a_refusal_is_grounded_and_needs_no_citation():
    for text in (REFUSAL, "Sorry, I do not know that from these documents."):
        report = check(text, SOURCES)
        assert report.refused and report.grounded and report.claims == []


def test_several_numbers_in_one_bracket_and_plural_words():
    report = check("Parameters can be in the path or not [1, 2].", SOURCES)
    assert report.claims[0].cited == [1, 2] and report.grounded
    assert "parameter" in words("Parameters") and "the" not in words("the path")
