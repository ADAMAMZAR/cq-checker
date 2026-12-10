"""Tests for page-level and markdown chunking."""

from app.services import chunker


def test_estimate_tokens():
    assert chunker.estimate_tokens("x" * 400) == 100
    assert chunker.estimate_tokens("") == 0


def test_a_page_with_text_is_one_chunk():
    assert chunker.chunk_page(3, "  Some text.  ") == {"page_number": 3, "content": "Some text."}


def test_an_empty_page_gives_no_chunk():
    assert chunker.chunk_page(1, "") is None
    assert chunker.chunk_page(1, "   ") is None


def test_chunk_pages_keeps_page_numbers_and_skips_empty_pages():
    pages = [{"page_number": 1, "text": "one"}, {"page_number": 2, "text": " "}, {"page_number": 3, "text": "three"}]
    assert [c["page_number"] for c in chunker.chunk_pages(pages)] == [1, 3]
