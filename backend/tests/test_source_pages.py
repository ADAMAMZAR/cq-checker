"""Question chunks of a markdown file, cited by the page of the PDF they are printed on."""

import pytest

from app.services.rag.citations import _build_context, _reindex_citations
from app.services.rag.selection import Page, build_results
from app.services.source_pages import SourcePageError, locate_source_pages

PDF = [
    "Q1: How do I reset my password?\nUse Forgot Password.",
    "Q2: How do I log in?\nUse your e-mail. Q3: How do I create an",
    "attachment? Click Create.",
]


def test_each_chunk_gets_the_page_its_question_starts_on():
    chunks = [
        "## How do I reset my password? (access)\n\nUse Forgot Password.",
        "## How do I log in? (eMP)\n\nUse your e-mail.",
        "## How do I create an attachment? (eMP)\n\nClick Create.",
    ]
    assert locate_source_pages(chunks, PDF) == [1, 2, 2]


@pytest.mark.parametrize("chunks", [
    ["## How do I delete my account? (access)"],
    ["Text without a heading"],
    ["## How do I log in?", "## How do I reset my password?"],  # not in the PDF's order
])
def test_a_chunk_that_cannot_be_placed_is_an_error(chunks):
    with pytest.raises(SourcePageError):
        locate_source_pages(chunks, PDF)


def _page(number, source_page):
    return Page(page_id=f"p{number}", document_id="d", page_number=number, title="FAQ", section_id=number,
                cluster_id=None, regions={"MY"}, doc_regions=["MY"], relevance=3, content=f"## Q{number}",
                source_page=source_page)


def test_citation_and_prompt_show_the_pdf_page_not_the_chunk_number():
    results = build_results([_page(75, 19), _page(90, None)], ["MY"])
    context = _build_context(results)
    assert "(source: FAQ, page 19)" in context and "--- Page 19 ---" in context
    assert "(source: FAQ, page 90)" in context

    _, sources = _reindex_citations("A [1]. B [2].", results)
    assert [s["page_number"] for s in sources] == [19, 90]


def test_two_questions_on_one_pdf_page_keep_their_own_citations():
    results = build_results([_page(10, 4), _page(12, 4)], ["MY"])
    answer, sources = _reindex_citations("A [1]. B [2].", results)
    assert answer == "A [1]. B [2]."
    assert [s["page_number"] for s in sources] == [4, 4]


def test_an_answer_that_cites_nothing_has_no_sources():
    results = [{"title": "eMP Guide", "page_number": 8, "parent_content": "Create a draft"}]
    for answer in ("I apologize, but my assistance is limited.", "https://supplier.ariba.com", "See [9]."):
        assert _reindex_citations(answer, results) == (answer, [])
