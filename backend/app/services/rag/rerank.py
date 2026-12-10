"""Flash-Lite reranker over compact page cards.

The model sees one short card per candidate page (title, section, English summary, keywords),
not the page text, and returns a graded relevance per page it considers relevant. Graded
relevance, not a fixed top-k, is what lets one question keep 3 pages and another keep 30.

On any failure or timeout the reranker falls back to the fusion order (top pages per region by
RRF score). The result carries `fallback=True`, so an evaluation can tell how often it fired.
"""

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from google.genai import types

from app.config import settings
from app.repositories.retrieval_v2 import Candidate
from app.services.pricing import billed_output_tokens
from app.services.rag.client import _get_client

logger = logging.getLogger(__name__)

PER_REGION_CARDS = 20
RERANK_TIMEOUT_S = 6.0
FALLBACK_PER_REGION = 6
MAX_KEYWORDS = 8
CACHE_SIZE = 512

# Keyed by the whole prompt (question, earlier question, regions and every card), so a changed
# corpus changes the key. Fallback results are never kept.
_cache: "OrderedDict[str, tuple]" = OrderedDict()


def clear_cache() -> None:
    _cache.clear()


EARLIER = """Earlier in this conversation the user asked: {earlier}
Use that only to understand what the question above refers to. If the question has its own topic, ignore the earlier one.
"""
PROMPT = """You select the pages of supplier-onboarding documents that are needed to answer a question.
Each card is one page: id | regions | document | page | section | summary | keywords.

Question: {question}
{earlier}Regions the answer must cover: {regions}

Give every relevant page a relevance:
  3 = states the answer or a key step of the procedure asked about
  2 = needed supporting detail (an earlier or later step of the same procedure, a prerequisite, a rule that applies)
  1 = only loosely related
Leave out pages that are not relevant. Rate each page on what it says, whatever region it comes from, so that every
region in scope can get its own relevant pages. Also give breadth:
  narrow = one fact or one screen, procedure = a multi-step process, broad = several procedures or topics.

{cards}"""
SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "breadth": {"type": "STRING", "enum": ["narrow", "procedure", "broad"]},
        "pages": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "id": {"type": "INTEGER"}, "relevance": {"type": "INTEGER"}},
            "required": ["id", "relevance"]}},
    },
    "required": ["breadth", "pages"],
}


@dataclass
class RerankResult:
    relevance: Dict[str, int]  # page_id -> 1..3
    breadth: str
    fallback: bool
    error: Optional[str] = None
    cards: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    page_ids: List[str] = field(default_factory=list)  # card order, id n is page_ids[n - 1]


def pick_cards(
    candidates: Sequence[Candidate], regions: Sequence[str], per_region: int = PER_REGION_CARDS,
) -> List[Candidate]:
    """Top candidates per region by fusion score, one card per page even when it serves several regions."""
    chosen: Dict[str, Candidate] = {}
    for region in regions:
        rows = sorted((c for c in candidates if c.region == region), key=lambda c: (-c.rrf, c.page_id))
        for cand in rows[:per_region]:
            chosen.setdefault(cand.page_id, cand)
    return sorted(chosen.values(), key=lambda c: (c.title, c.page_number))


def card_text(index: int, cand: Candidate, regions: Sequence[str]) -> str:
    shared = ",".join(r for r in regions if r in cand.doc_regions) or ",".join(cand.doc_regions)
    keywords = ", ".join(cand.keywords_en[:MAX_KEYWORDS])
    summary = (cand.summary_en or "").replace("\n", " ")
    return f"{index} | {shared} | {cand.title} | p{cand.page_number} | {cand.section_title or '-'} | {summary} | {keywords}"


def fallback_relevance(
    candidates: Sequence[Candidate], regions: Sequence[str], per_region: int = FALLBACK_PER_REGION,
) -> Dict[str, int]:
    keep: Dict[str, int] = {}
    for region in regions:
        rows = sorted((c for c in candidates if c.region == region), key=lambda c: (-c.rrf, c.page_id))
        for cand in rows[:per_region]:
            keep.setdefault(cand.page_id, 2)
    return keep


async def _generate(prompt: str):
    return await _get_client().aio.models.generate_content(
        model=settings.gemini_chat_model,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json", response_schema=SCHEMA, temperature=0,
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
        ),
    )


async def rerank(
    question: str,
    candidates: Sequence[Candidate],
    regions: Sequence[str],
    *,
    per_region: int = PER_REGION_CARDS,
    timeout_s: float = RERANK_TIMEOUT_S,
    earlier: Optional[str] = None,
) -> RerankResult:
    start = time.monotonic()
    cards = pick_cards(candidates, regions, per_region)
    page_ids = [c.page_id for c in cards]

    def done(**kwargs) -> RerankResult:
        return RerankResult(cards=len(cards), page_ids=page_ids, latency_ms=int((time.monotonic() - start) * 1000), **kwargs)

    if not cards:
        return done(relevance={}, breadth="narrow", fallback=False)
    if not settings.gemini_api_key:
        return done(relevance=fallback_relevance(candidates, regions), breadth="procedure", fallback=True, error="no api key")
    prompt = PROMPT.format(
        question=question, regions=", ".join(regions),
        earlier=EARLIER.format(earlier=earlier) if earlier else "",
        cards="\n".join(card_text(i, c, regions) for i, c in enumerate(cards, 1)),
    )
    key = hashlib.sha256(f"{settings.gemini_chat_model}\n{prompt}".encode("utf-8")).hexdigest()
    if key in _cache:
        _cache.move_to_end(key)
        relevance, breadth = _cache[key]
        return done(relevance=dict(relevance), breadth=breadth, fallback=False)
    try:
        response = await asyncio.wait_for(_generate(prompt), timeout=timeout_s)
        data = json.loads(response.text)
        relevance: Dict[str, int] = {}
        for item in data["pages"]:
            index, grade = int(item["id"]), int(item["relevance"])
            if 1 <= index <= len(cards) and 1 <= grade <= 3:  # the schema cannot constrain integers; check here
                relevance[page_ids[index - 1]] = max(relevance.get(page_ids[index - 1], 0), grade)
        usage = response.usage_metadata
        _cache[key] = (dict(relevance), data["breadth"])
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
        return done(
            relevance=relevance, breadth=data["breadth"], fallback=False,
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            output_tokens=billed_output_tokens(usage),
        )
    except Exception as e:  # timeout, API error, malformed JSON: never fail the answer because of the reranker
        logger.warning(f"rerank failed, using fusion order: {type(e).__name__}: {str(e)[:120]}")
        return done(relevance=fallback_relevance(candidates, regions), breadth="procedure", fallback=True,
                    error=f"{type(e).__name__}: {str(e)[:120]}")
