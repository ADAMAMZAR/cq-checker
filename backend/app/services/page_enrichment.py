"""Everything the v2 retrieval needs from a page besides its text, computed at ingest time.

Section map (no model), an English summary and keywords per page (one Flash-Lite call per few
pages), the keyword-search text and the v2 embedding. All model and embedding calls happen
before anything is written, and any failure raises: an ingest that cannot enrich a page stops
instead of storing a page the new search cannot find.

The enrichment prompt and schema are the ones used for the existing pages, so new pages give
the reranker cards in the same style.
"""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence

from app.config import settings
from app.services import embeddings
from app.services.pricing import billed_output_tokens, cost_usd, estimate_embedding_cost
from app.services.rag.scope import CHINESE_PATTERN, REGION_ORDER, VIETNAMESE_PATTERN, explicit_regions
from app.services.sections import build_section_map

logger = logging.getLogger(__name__)

BATCH, WORKERS, MAX_PAGE_CHARS, MAX_EMBED_CHARS, ATTEMPTS = 5, 4, 6000, 20000, 6

PROMPT = """You index pages of supplier-onboarding documents for a search system. Pages may be in English, Traditional Chinese or Vietnamese.
For EACH page below write, in English only:
- summary_en: 2-3 sentences saying what the page covers, keeping every concrete detail a user might search for (screen or button names, form codes, amounts, email addresses, phone numbers, URLs, deadlines, who must act).
- keywords_en: 6-12 short English search terms a user might type, including translated key terms from the page's own language.
Describe only what is on the page. Do not invent details. Return one entry per page, using the page number given.

{pages}"""
SCHEMA = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
    "page": {"type": "INTEGER"}, "summary_en": {"type": "STRING"},
    "keywords_en": {"type": "ARRAY", "items": {"type": "STRING"}}},
    "required": ["page", "summary_en", "keywords_en"]}}


class EnrichmentError(RuntimeError):
    pass


@dataclass
class PageFields:
    page_number: int
    section_id: int
    section_title: Optional[str]
    continues_prev: bool
    summary_en: Optional[str] = None
    keywords_en: Optional[List[str]] = None
    search_text: Optional[str] = None
    embedding_v2: Optional[List[float]] = None
    enriched_at: Optional[datetime] = None
    cost_usd: float = 0.0  # this page's share of the summary call, plus its embedding; not a column


# ── document-level fields ───────────────────────────────────────────────────

def normalize_regions(regions: Sequence[str]) -> List[str]:
    """Regions in fixed order. 'GENERAL' means every region. Raises ValueError on an unknown code or none."""
    wanted = set()
    for region in regions or []:
        code = str(region).upper().strip()
        if code == "GENERAL":
            wanted.update(REGION_ORDER)
        elif code in REGION_ORDER:
            wanted.add(code)
        else:
            raise ValueError(f"Unknown region '{region}'. Use MY, AU, TW, VN.")
    if not wanted:
        raise ValueError("At least one region is required.")
    return [r for r in REGION_ORDER if r in wanted]


def suggest_regions(title: str) -> List[str]:
    """Regions named in a title (word-boundary match); every region when it names none."""
    return explicit_regions(title) or list(REGION_ORDER)


def legacy_region(regions: Sequence[str]) -> str:
    """Value for the old single-valued `documents.region` column, which v1 retrieval still reads.

    v1 cannot express a subset, so anything but exactly one region becomes GENERAL: showing a
    document too widely is safer than hiding it.
    """
    return regions[0] if len(regions) == 1 else "GENERAL"


def detect_language(text: str) -> str:
    """Stored language code: en, zh-Hant or vi."""
    if CHINESE_PATTERN.search(text or ""):
        return "zh-Hant"
    if VIETNAMESE_PATTERN.search(text or ""):
        return "vi"
    return "en"


# ── page-level fields ───────────────────────────────────────────────────────

def build_search_text(content: str, summary: str, keywords: Sequence[str]) -> str:
    return f"{content}\n{summary}\n{' '.join(keywords)}"


def embedding_text(group_or_title: str, title: str, section_title: Optional[str], summary: str, content: str) -> str:
    head = f"{group_or_title} | {title}" + (f" | section: {section_title}" if section_title else "")
    return f"{head}\n{summary}\n\n{content[:MAX_EMBED_CHARS]}"


def section_fields(contents: Sequence[str]) -> List[PageFields]:
    """Section ids and titles for pages in order; page_number is the position, to be replaced by the caller."""
    return [PageFields(page_number=i, section_id=s.section_id, section_title=s.section_title, continues_prev=s.continues_prev)
            for i, s in enumerate(build_section_map(contents), 1)]


def _summarise_batch(client, types, batch: Sequence[tuple], costs: Dict[int, float]) -> Dict[int, dict]:
    pages = "\n\n".join(f"=== PAGE {n} ===\n{content[:MAX_PAGE_CHARS]}" for n, content in batch)
    wanted = {n for n, _ in batch}
    error = "unknown error"
    for attempt in range(ATTEMPTS):
        try:
            response = client.models.generate_content(
                model=settings.gemini_chat_model, contents=PROMPT.format(pages=pages),
                config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=SCHEMA, temperature=0),
            )
            usage = response.usage_metadata
            asked = getattr(usage, "prompt_token_count", None)
            spent = cost_usd(settings.gemini_chat_model, asked if isinstance(asked, int) else 0, billed_output_tokens(usage))
            for n in wanted:  # a rejected attempt was still billed, so costs add up across attempts
                costs[n] = costs.get(n, 0.0) + spent / len(wanted)
            data = {d["page"]: d for d in json.loads(response.text)}
            if set(data) != wanted:
                raise ValueError(f"pages returned {sorted(data)}")
            for d in data.values():
                if not d["summary_en"].strip() or not [k for k in d["keywords_en"] if k.strip()]:
                    raise ValueError("empty summary or keywords")
            return data
        except Exception as e:  # retry on any API or format problem, then fail loudly
            error = f"{type(e).__name__}: {str(e)[:120]}"
            time.sleep(min(30, 2 ** attempt))
    raise EnrichmentError(f"Could not summarise pages {sorted(wanted)}: {error}")


def summarise_pages(pages: Sequence[tuple], costs: Optional[Dict[int, float]] = None) -> Dict[int, tuple]:
    """{page_number: (summary_en, keywords_en)} for (page_number, content) pairs. Raises EnrichmentError."""
    if not pages:
        return {}
    from app.services.rag.client import _get_client
    from google.genai import types

    client = _get_client()
    costs = {} if costs is None else costs
    batches = [pages[i:i + BATCH] for i in range(0, len(pages), BATCH)]
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(lambda b: _summarise_batch(client, types, b, costs), batches))
    out: Dict[int, tuple] = {}
    for data in results:
        for n, d in data.items():
            out[n] = (d["summary_en"].strip(), [k.strip() for k in d["keywords_en"] if k.strip()])
    return out


def enrich_pages(
    title: str,
    group_or_title: Optional[str],
    pages: Sequence[dict],
    sections: Dict[int, PageFields],
) -> Dict[int, PageFields]:
    """Summaries, search text and v2 embeddings for `pages` ({page_number, content}), using `sections`
    (keyed by page number) for the section of each. Raises before returning anything if any step fails."""
    costs: Dict[int, float] = {}
    summaries = summarise_pages([(p["page_number"], p["content"]) for p in pages], costs)
    now = datetime.now(timezone.utc)
    fields: Dict[int, PageFields] = {}
    for p in pages:
        n = p["page_number"]
        base = sections[n]
        summary, keywords = summaries[n]
        fields[n] = PageFields(
            page_number=n, section_id=base.section_id, section_title=base.section_title, continues_prev=base.continues_prev,
            summary_en=summary, keywords_en=keywords,
            search_text=build_search_text(p["content"], summary, keywords), enriched_at=now,
        )
    texts = [embedding_text(group_or_title or title, title, fields[p["page_number"]].section_title,
                            fields[p["page_number"]].summary_en, p["content"]) for p in pages]
    for p, text, vector in zip(pages, texts, embeddings.embed_documents(texts)):
        n = p["page_number"]
        fields[n].embedding_v2 = vector
        # The page is embedded twice, for the old index and for the new one.
        fields[n].cost_usd = costs.get(n, 0.0) + estimate_embedding_cost([text, p["content"]])
    return fields
