import asyncio

import pytest

from app.repositories.retrieval_v2 import Candidate
from app.services.rag import rerank as rr


def cand(page_id, region, rrf, title="Guide", page=1, doc_regions=("MY", "AU")):
    return Candidate(page_id=page_id, document_id="d1", page_number=page, title=title, region=region,
                     doc_regions=list(doc_regions), doc_type="guide", section_id=1, section_title="S", summary_en="sum",
                     keywords_en=["k1", "k2"], cluster_id=None, rrf=rrf, dense_rank=1, keyword_rank=None, dense_distance=0.1)


def test_pick_cards_takes_top_per_region_and_one_card_per_page():
    cands = [cand("a", "MY", 0.9), cand("a", "AU", 0.8), cand("b", "MY", 0.5), cand("c", "AU", 0.4)]
    cards = rr.pick_cards(cands, ["MY", "AU"], per_region=1)
    assert sorted(c.page_id for c in cards) == ["a"]  # a is the top page for both regions
    assert sorted(c.page_id for c in rr.pick_cards(cands, ["MY", "AU"], per_region=2)) == ["a", "b", "c"]


def test_fallback_keeps_fusion_order_per_region():
    cands = [cand(str(i), "MY", 1 / (i + 1)) for i in range(10)]
    keep = rr.fallback_relevance(cands, ["MY"], per_region=3)
    assert sorted(keep) == ["0", "1", "2"] and set(keep.values()) == {2}


class FakeResponse:
    def __init__(self, text):
        self.text = text
        self.usage_metadata = type("U", (), {"prompt_token_count": 100, "candidates_token_count": 20})()


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setattr(rr.settings, "gemini_api_key", "test-key")


def test_rerank_maps_card_ids_back_to_pages_and_ignores_unknown_ids(monkeypatch):
    cands = [cand("p1", "MY", 0.9, page=1), cand("p2", "MY", 0.8, page=2)]

    async def fake(prompt):
        return FakeResponse(
            '{"breadth": "procedure", "pages": [{"id": 2, "relevance": 3}, {"id": 9, "relevance": 3}, {"id": 1, "relevance": 7}]}')
    monkeypatch.setattr(rr, "_generate", fake)
    result = run(rr.rerank("q", cands, ["MY"]))
    assert result.relevance == {"p2": 3} and result.breadth == "procedure" and not result.fallback
    assert (result.input_tokens, result.output_tokens) == (100, 20)


def test_rerank_falls_back_on_error_and_on_malformed_output(monkeypatch):
    cands = [cand("p1", "MY", 0.9), cand("p2", "MY", 0.8, page=2)]

    async def boom(prompt):
        raise RuntimeError("429")

    async def junk(prompt):
        return FakeResponse("not json")
    for fake in (boom, junk):
        monkeypatch.setattr(rr, "_generate", fake)
        result = run(rr.rerank("q", cands, ["MY"]))
        assert result.fallback and result.error and set(result.relevance) == {"p1", "p2"}


def test_rerank_falls_back_on_timeout(monkeypatch):
    async def slow(prompt):
        await asyncio.sleep(1)
    monkeypatch.setattr(rr, "_generate", slow)
    result = run(rr.rerank("q", [cand("p1", "MY", 0.9)], ["MY"], timeout_s=0.05))
    assert result.fallback and "Timeout" in result.error


def test_no_candidates_is_not_a_fallback():
    result = run(rr.rerank("q", [], ["MY"]))
    assert result.relevance == {} and not result.fallback


def test_earlier_question_is_passed_to_the_prompt_separately(monkeypatch):
    seen = {}

    async def fake(prompt):
        seen["prompt"] = prompt
        return FakeResponse('{"breadth": "narrow", "pages": []}')
    monkeypatch.setattr(rr, "_generate", fake)
    run(rr.rerank("And in Taiwan?", [cand("p1", "TW", 0.9)], ["TW"], earlier="How do I self-register?"))
    assert "Question: And in Taiwan?" in seen["prompt"]
    assert "the user asked: How do I self-register?" in seen["prompt"]
    assert "ignore the earlier one" in seen["prompt"]
    run(rr.rerank("How do I reset it?", [cand("p1", "TW", 0.9)], ["TW"]))
    assert "Earlier in this conversation" not in seen["prompt"]
