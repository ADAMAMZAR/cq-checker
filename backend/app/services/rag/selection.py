"""Choose the evidence pages for an answer from the reranked candidates.

Steps, in order:
  1. Relevance cutoff: pages rated 2 or 3. A region with none falls back to its best rated-1 pages.
  2. Section expansion: for a "procedure" or "broad" question, the section of any page rated 3
     (or holding two kept pages) is filled in, up to SECTION_CAP pages around the kept ones.
  3. Cluster collapse: pages that say the same thing in several regional versions are sent once;
     the page that was dropped is recorded under `covers`, so no region silently loses its evidence.
  4. Token budget: if the evidence is too large, the least relevant expanded pages go first,
     taken from whichever region currently holds the most text, so no region uses up the budget.

The planning functions are pure; `select_evidence` is the only one that touches the database.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.retrieval_v2 import Candidate, CandidateSet
from app.services.rag.rerank import RerankResult
from app.services.rag.scope import REGION_ORDER

SECTION_CAP = 12
FALLBACK_LOW_PER_REGION = 3
CHAR_BUDGET = 120_000  # about 30k tokens


@dataclass
class Page:
    page_id: str
    document_id: str
    page_number: int
    title: str
    section_id: Optional[int]
    cluster_id: Optional[str]
    regions: Set[str]  # target regions this page serves
    doc_regions: Sequence[str] = ()
    language: Optional[str] = None
    relevance: float = 0.0  # 3, 2, 1 as rated; 0.5 for pages added by expansion
    chars: int = 0
    content: str = ""
    file_url: str = ""
    content_type: str = ""
    score: float = 0.0
    covers: List[dict] = field(default_factory=list)
    source_page: Optional[int] = None


@dataclass
class Selection:
    results: List[dict]
    pages_by_region: Dict[str, int]
    empty_regions: List[str]
    expanded: int = 0
    collapsed: int = 0
    dropped_for_budget: int = 0


def regions_by_page(candidates: Iterable[Candidate]) -> Dict[str, Set[str]]:
    out: Dict[str, Set[str]] = defaultdict(set)
    for c in candidates:
        out[c.page_id].add(c.region)
    return out


def keep_pages(candidates: Sequence[Candidate], relevance: Dict[str, int], regions: Sequence[str]) -> Dict[str, int]:
    """page_id -> relevance for pages to keep. Each region with no page rated 2+ gets its best rated-1 pages."""
    served = regions_by_page(candidates)
    kept = {p: r for p, r in relevance.items() if r >= 2}
    best = {c.page_id: c for c in candidates}
    for region in regions:
        if any(region in served[p] for p in kept):
            continue
        low = sorted((p for p, r in relevance.items() if r == 1 and region in served.get(p, ())),
                     key=lambda p: (-best[p].rrf, p))
        for p in low[:FALLBACK_LOW_PER_REGION]:
            kept[p] = 1
    return kept


def sections_to_expand(kept: Sequence[Page], breadth: str) -> Set[Tuple[str, int]]:
    if breadth == "narrow":
        return set()
    by_section: Dict[Tuple[str, int], List[Page]] = defaultdict(list)
    for p in kept:
        if p.section_id is not None:
            by_section[(p.document_id, p.section_id)].append(p)
    return {key for key, pages in by_section.items() if len(pages) >= 2 or any(p.relevance >= 3 for p in pages)}


def fill_section(section_pages: Sequence[int], kept_pages: Sequence[int], cap: int = SECTION_CAP) -> List[int]:
    """Page numbers to use from one section: every kept page, then the pages nearest to them, up to `cap`."""
    chosen = set(kept_pages)
    for number in sorted(set(section_pages) - chosen, key=lambda n: (min(abs(n - k) for k in kept_pages), n)):
        if len(chosen) >= cap:
            break
        chosen.add(number)
    return sorted(chosen)


def collapse_clusters(pages: List[Page], target_regions: Sequence[str]) -> Tuple[List[Page], int]:
    """Keep one page per cluster; the others are listed on it under `covers`."""
    by_cluster: Dict[str, List[Page]] = defaultdict(list)
    for p in pages:
        if p.cluster_id:
            by_cluster[p.cluster_id].append(p)
    drop: Set[str] = set()

    def preference(p: Page):
        first = min((REGION_ORDER.index(r) for r in p.regions if r in REGION_ORDER), default=len(REGION_ORDER))
        return (p.language != "en", first, p.title, p.page_number)

    for members in by_cluster.values():
        if len({p.document_id for p in members}) < 2:
            continue
        keeper, *others = sorted(members, key=preference)
        for other in others:
            keeper.regions |= other.regions
            keeper.relevance = max(keeper.relevance, other.relevance)
            keeper.covers.append({"document_id": other.document_id, "title": other.title, "page": other.page_number,
                                  "regions": sorted(other.regions), "doc_regions": sorted(other.doc_regions)})
            drop.add(other.page_id)
    return [p for p in pages if p.page_id not in drop], len(drop)


def apply_budget(pages: List[Page], budget_chars: int = CHAR_BUDGET) -> Tuple[List[Page], int]:
    """Drop the least relevant pages, always from the region holding the most text, until within budget."""
    kept = list(pages)
    dropped = 0
    while sum(p.chars for p in kept) > budget_chars and len(kept) > 1:
        size: Dict[str, int] = defaultdict(int)
        for p in kept:
            for r in p.regions:
                size[r] += p.chars
        heaviest = max(size, key=lambda r: (size[r], r))
        candidates = [p for p in kept if heaviest in p.regions] or kept
        victim = min(candidates, key=lambda p: (p.relevance, -p.page_number, p.page_id))
        kept.remove(victim)
        dropped += 1
    return kept, dropped


def applies_to(pages: Sequence[Page], regions: Sequence[str]) -> List[str]:
    """Target regions the evidence applies to: the regions of its documents, including covered pages.

    This is not `Page.regions`, which only records whose candidate list the page appeared in. A guide
    written for all four regions applies to Taiwan even if it ranked only in Malaysia's search.
    """
    covered = {r for p in pages for r in p.doc_regions}
    covered |= {r for p in pages for c in p.covers for r in c.get("doc_regions", [])}
    return [r for r in REGION_ORDER if r in covered and r in regions]


def build_results(pages: Sequence[Page], regions: Sequence[str]) -> List[dict]:
    """One result per contiguous run of pages in a document, in the shape the answer step reads."""
    by_doc: Dict[str, List[Page]] = defaultdict(list)
    for p in pages:
        by_doc[p.document_id].append(p)
    runs: List[List[Page]] = []
    for doc_pages in by_doc.values():
        current: List[Page] = []
        for p in sorted(doc_pages, key=lambda x: x.page_number):
            if current and p.page_number != current[-1].page_number + 1:
                runs.append(current)
                current = []
            current.append(p)
        if current:
            runs.append(current)
    results = []
    for run in runs:
        seeds = [p for p in run if p.relevance >= 1]
        top = max(seeds or run, key=lambda p: (p.relevance, p.score, -p.page_number))
        run_regions = {r for p in run for r in p.regions}
        ordered = [r for r in REGION_ORDER if r in run_regions]
        stitched = "\n\n".join(f"--- Page {p.source_page or p.page_number} ---\n{p.content.strip()}" for p in run if p.content.strip())
        results.append({
            "page_id": top.page_id,
            "page_content": top.content,
            "parent_content": stitched or top.content,
            "page_number": top.page_number,
            "source_page": top.source_page,
            "seed_pages": sorted(p.page_number for p in seeds),
            "context_pages": [p.page_number for p in run if p.content.strip()],
            "page_number_start": run[0].page_number,
            "page_number_end": run[-1].page_number,
            "document_id": top.document_id,
            "title": top.title,
            "region": ordered[0] if ordered else "GENERAL",
            "regions": ordered,
            "applies_to": applies_to(run, regions),
            "relevance": max(p.relevance for p in run),
            "covers": [c for p in run for c in p.covers],
            "file_url": top.file_url,
            "content_type": top.content_type,
            "combined_score": max(p.score for p in run),
        })
    first = {r: i for i, r in enumerate(REGION_ORDER)}
    results.sort(key=lambda r: (first.get(r["region"], 99), -r["relevance"], r["title"], r["page_number_start"]))
    return results


_PAGE_COLUMNS = """
    dp.id::text AS page_id, dp.document_id::text AS document_id, dp.page_number, dp.source_page, dp.section_id,
    dp.cluster_id::text AS cluster_id, dp.content, d.title, d.regions AS doc_regions, d.language,
    COALESCE(os.file_url, '') AS file_url, COALESCE(os.content_type, '') AS content_type
    FROM document_pages dp JOIN documents d ON d.id = dp.document_id
    LEFT JOIN object_storage os ON os.id = d.object_id
"""


async def _load_pages(session: AsyncSession, ids: Sequence[str], sections: Sequence[Tuple[str, int]]) -> List:
    rows = {}
    if ids:
        result = await session.execute(text(f"SELECT {_PAGE_COLUMNS} WHERE dp.id = ANY(CAST(:ids AS uuid[]))"), {"ids": list(ids)})
        rows.update({r.page_id: r for r in result})
    if sections:
        result = await session.execute(text(
            f"SELECT {_PAGE_COLUMNS} WHERE (dp.document_id, dp.section_id) IN "
            "(SELECT unnest(CAST(:docs AS uuid[])), unnest(CAST(:secs AS int[])))"),
            {"docs": [d for d, _ in sections], "secs": [s for _, s in sections]})
        rows.update({r.page_id: r for r in result})
    return list(rows.values())


async def select_evidence(
    session: AsyncSession,
    found: CandidateSet,
    reranked: RerankResult,
    regions: Sequence[str],
    *,
    breadth: Optional[str] = None,
    char_budget: int = CHAR_BUDGET,
) -> Selection:
    breadth = breadth or reranked.breadth
    served = regions_by_page(found.candidates)
    cand = {c.page_id: c for c in found.candidates}
    kept = keep_pages(found.candidates, reranked.relevance, regions)
    if not kept:
        return Selection(results=[], pages_by_region={r: 0 for r in regions}, empty_regions=list(regions))

    seed_pages = [
        Page(page_id=p, document_id=cand[p].document_id, page_number=cand[p].page_number, title=cand[p].title,
             section_id=cand[p].section_id, cluster_id=cand[p].cluster_id, regions=set(served[p]) & set(regions),
             relevance=float(rel), score=cand[p].rrf)
        for p, rel in kept.items()
    ]
    expand = sections_to_expand(seed_pages, breadth)
    rows = await _load_pages(session, list(kept), sorted(expand))
    row_by_id = {r.page_id: r for r in rows}

    pages: Dict[str, Page] = {}
    for p in seed_pages:
        pages[p.page_id] = p
    expanded = 0
    for key in expand:
        in_section = [r for r in rows if (r.document_id, r.section_id) == key]
        seeds_here = [p for p in seed_pages if (p.document_id, p.section_id) == key]
        wanted = set(fill_section([r.page_number for r in in_section], [p.page_number for p in seeds_here]))
        region_union = set().union(*(p.regions for p in seeds_here))
        for r in in_section:
            if r.page_number in wanted and r.page_id not in pages:
                pages[r.page_id] = Page(
                    page_id=r.page_id, document_id=r.document_id, page_number=r.page_number, title=r.title,
                    section_id=r.section_id, cluster_id=r.cluster_id, regions=set(region_union), relevance=0.5)
                expanded += 1
    for page_id, page in pages.items():
        row = row_by_id[page_id]
        page.content, page.chars = row.content or "", len(row.content or "")
        page.doc_regions, page.language = list(row.doc_regions or []), row.language
        page.file_url, page.content_type = row.file_url, row.content_type
        page.source_page = row.source_page

    chosen, collapsed = collapse_clusters(list(pages.values()), regions)
    chosen, dropped = apply_budget(chosen, char_budget)
    results = build_results(chosen, regions)
    per_region = {r: sum(1 for p in chosen if r in applies_to([p], regions)) for r in regions}
    empty = [r for r in regions if not per_region[r]]
    return Selection(results=results, pages_by_region=per_region, empty_regions=empty,
                     expanded=expanded, collapsed=collapsed, dropped_for_budget=dropped)
