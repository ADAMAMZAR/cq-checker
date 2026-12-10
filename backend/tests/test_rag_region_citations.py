"""A region's section must not cite another region's source, however the text is chunked."""

import pytest

from app.services.rag.layout import MODEL, LayoutDecision, MarkerParser, foreign_sources

RESULTS = [{"applies_to": ["MY"]}, {"applies_to": ["VN"]}, {"applies_to": ["MY", "VN"]}]
DECISION = LayoutDecision(MODEL, "model", ("MY", "VN"), ("MY", "VN"), ())
ANSWER = (
    "@@LAYOUT PER_REGION\n@@REGION MY\n1. Open the form [1].\n"
    "@@REGION VN\n1. Add the account [2].\n2. Submit your response [1].\n3. Keep a copy [1, 3].\n4. See note [2024].\n"
)


def _run(chunk_size):
    parser = MarkerParser(DECISION, "en", foreign_sources(RESULTS, DECISION.targets))
    streamed = ""
    for start in range(0, len(ANSWER), chunk_size):
        streamed += "".join(e.text for e in parser.feed(ANSWER[start:start + chunk_size]) if e.kind == "text")
    streamed += "".join(e.text for e in parser.finish() if e.kind == "text")
    return parser, streamed


@pytest.mark.parametrize("chunk_size", [1, 2, 3, 7, len(ANSWER)])
def test_another_regions_number_is_never_shown(chunk_size):
    parser, streamed = _run(chunk_size)
    assert streamed == parser.text
    assert "1. Open the form [1]." in streamed  # Malaysia keeps its own source
    assert "2. Submit your response." in streamed
    assert "3. Keep a copy [3]." in streamed  # the shared source stays
    assert "4. See note [2024]." in streamed  # not a source number, left alone
    assert parser.removed_citations == ["VN:1", "VN:1"]
    assert parser.violations == []
