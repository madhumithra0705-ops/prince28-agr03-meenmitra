"""POST /v1/ask with a fake retriever and a fake model: the whole RAG flow, offline."""

import json

from meenmitra.llm.gateway import LLMError
from meenmitra.rag.grounding import REFUSAL
from tests.unit.helpers import hit

GOOD = "Path parameters are declared with curly braces in the path [1]."


def ask(client, question="How do I declare a path parameter?", **body):
    return client.post("/v1/ask", json={"question": question, **body})


def test_an_answer_cites_the_page_it_came_from(client, llm, retriever):
    llm.script = ["docs", GOOD]  # the router's label, then the answer
    r = ask(client)
    assert r.status_code == 200
    body = r.json()
    assert body["refused"] is False and body["answer"] == GOOD and body["route"] == "docs"
    (cite,) = body["citations"]
    assert cite == {
        "source": 1,
        "document": "Guide 1",
        "url": "https://x.test/guide-1",
        "page": 1,
        "section": "Guide > Part 1",
        "snippet": "Path parameters are declared with curly braces in the path.",
    }
    assert body["grounding"]["grounded"] and body["llm"]["provider"] == "fake"


def test_east_coast_ban_cites_answer_key_page_26(client, llm, retriever):
    broad = hit(
        40,
        "The Government of Tamil Nadu imposes a fishing ban every year "
        "for 61 days from April 15th to June 14th.",
        document="POLICY NOTE",
        url="https://www.nitiforstates.gov.in/public-assets/Policy/policy_files/GSS1155A000607.pdf",
        page_no=40,
        page_end=41,
        headings=["POLICY NOTE", "Fishing Ban Period"],
        score=0.89,
    )
    answer_key = hit(
        26,
        "The 61-day fishing ban period is implemented from April 15th "
        "to June 14th in the East Coast region and June 1st to July 31st "
        "in the West Coast region.",
        document="POLICY NOTE",
        url="https://www.nitiforstates.gov.in/public-assets/Policy/policy_files/GSS1155A000607.pdf",
        page_no=26,
        page_end=26,
        headings=["POLICY NOTE", "fishermen families during Fishing"],
        score=0.795,
    )

    retriever.hits = [broad, answer_key]
    llm.script = [
        "docs",
        "The 61-day fishing ban period is implemented from April 15th "
        "to June 14th in the East Coast region [1].",
    ]

    response = ask(
        client,
        "When is the annual fishing ban on Tamil Nadus east coast?",
    )

    assert response.status_code == 200
    body = response.json()

    assert body["refused"] is False
    assert body["citations"][0]["page"] == 26
    assert "implemented from April 15th" in body["citations"][0]["snippet"]


def test_the_model_sees_numbered_sources_and_the_question_as_data(client, llm):
    llm.script = ["docs", GOOD]
    ask(client)
    system, user = llm.seen[1]["messages"]
    assert "Answer ONLY from the numbered sources" in system["content"]
    assert '<source id="1" document="Guide 1" page="1" section="Guide > Part 1">' in user["content"]
    assert '<source id="2"' in user["content"] and user["content"].endswith("</question>")
    assert llm.seen[1]["temperature"] == 0


def test_a_personal_question_is_refused_before_any_search(client, llm, retriever):
    llm.script = ["personal"]
    body = ask(client, "Why is my app slow right now?").json()
    assert body["refused"] and body["answer"] == REFUSAL and body["route"] == "personal"
    assert "live or personal" in body["reason"] and retriever.seen == [] and llm.calls == 1


def test_no_close_chunk_means_a_refusal_without_calling_the_model(client, llm, retriever):
    retriever.hits = [hit(1, "Something unrelated.", score=0.2)]
    llm.script = ["docs"]
    body = ask(client).json()
    assert body["refused"] and "close enough" in body["reason"] and llm.calls == 1


def test_the_model_saying_it_does_not_know_is_passed_on(client, llm):
    llm.script = ["docs", REFUSAL]
    body = ask(client).json()
    assert body["refused"] and "don't contain" in body["reason"] and body["citations"] == []


def test_an_answer_with_an_invented_citation_is_withheld(client, llm):
    llm.script = ["docs", "Path parameters were invented in 2019 by Guido [7]."]
    body = ask(client).json()
    assert body["refused"] and body["answer"] == REFUSAL and "withheld" in body["reason"]
    assert body["grounding"]["unknown_sources"] == [7]


def test_streaming_sends_pieces_then_the_citations(client, llm):
    llm.script = ["docs", GOOD]
    with client.stream("POST", "/v1/ask", json={"question": "path?", "stream": True}) as r:
        assert r.status_code == 200
        text = r.read().decode()
    events = [block for block in text.strip().split("\n\n")]
    assert events[0].startswith("data: ") and '"delta"' in events[0]
    assert events[-1].startswith("event: done")
    done = json.loads(events[-1].split("data: ", 1)[1])
    assert done["citations"][0]["page"] == 1 and done["answer"] == GOOD


def test_a_dead_model_is_a_503_and_filters_are_checked(client, llm, retriever):
    llm.script = ["docs", LLMError("down", retryable=False)]
    assert ask(client).status_code == 503
    bad = ask(client, filters={"Bad-Name": "x"})
    assert bad.status_code == 400
    llm.script = ["docs", GOOD]
    ask(client, filters={"year": "2024"})
    assert retriever.seen[-1]["filters"] == {"year": "2024"}
