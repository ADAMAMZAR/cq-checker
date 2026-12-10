"""Tests for the PDF -> Markdown parser (Gemini Vision, PyMuPDF only without a key)."""

from unittest.mock import MagicMock, patch

import pytest

from app.services import parser


def _make_pdf(*texts) -> bytes:
    import fitz
    doc = fitz.open()
    for text in texts:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _client(answer_for_call):
    """A fake genai client whose generate_content calls `answer_for_call(n)` for the n-th call."""
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        result = answer_for_call(len(calls))
        if isinstance(result, Exception):
            raise result
        return MagicMock(text=result, usage_metadata=MagicMock(prompt_token_count=10, candidates_token_count=2))

    client = MagicMock()
    client.models.generate_content.side_effect = generate
    return client, calls


def _parse(pdf, answer_for_call):
    client, calls = _client(answer_for_call)
    with patch.object(parser.settings, "gemini_api_key", "test"), patch("google.genai.Client", return_value=client), \
            patch.object(parser.time, "sleep"):
        return parser.parse_pdf_to_markdown(pdf), calls


def test_without_a_key_the_selectable_text_is_used():
    pages, in_t, _, cost = parser.parse_pdf_to_markdown(_make_pdf("Page one content", "Page two content"))
    assert [p["page_number"] for p in pages] == [1, 2] and "Page one" in pages[0]["text"]
    assert in_t == 0 and cost == 0.0


def test_vision_text_is_returned_with_token_counts():
    (pages, in_t, out_t, cost), _ = _parse(_make_pdf("Page one"), lambda n: "# Intro\nbody")
    assert pages == [{"page_number": 1, "text": "# Intro\nbody"}]
    assert (in_t, out_t) == (10, 2) and cost > 0


def test_a_transient_failure_is_retried():
    (pages, *_), calls = _parse(_make_pdf("Page one"), lambda n: RuntimeError("503") if n == 1 else "# ok")
    assert pages[0]["text"] == "# ok" and len(calls) == 2


def test_a_page_the_model_cannot_read_raises_instead_of_storing_raw_text():
    with pytest.raises(parser.OCRError) as caught:
        _parse(_make_pdf("Page one"), lambda n: RuntimeError("quota"))
    assert caught.value.failed_pages == [1] and "Nothing was stored" in str(caught.value)


def test_an_empty_answer_for_a_page_with_text_is_a_failure():
    with pytest.raises(parser.OCRError):
        _parse(_make_pdf("Page one"), lambda n: "")


def test_a_blank_page_is_skipped_not_failed():
    (pages, *_), _ = _parse(_make_pdf(""), lambda n: "")
    assert pages == []
