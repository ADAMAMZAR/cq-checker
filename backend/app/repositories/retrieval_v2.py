"""Candidate retrieval for the redesigned RAG: per-region dense + keyword search fused with RRF.

One SQL round trip returns up to `per_leg` dense and `per_leg` keyword hits for EACH target region,
so a region with many documents cannot crowd out the others. A page that belongs to several
regions is returned once per region it was searched for.

Dense search uses `embedding_v2` (contextual page embeddings). Keyword search uses `search_tsv`
('simple' config over page text + English summary + keywords).
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

RRF_K = 60
PER_LEG = 25

# The 'simple' text-search config keeps stopwords, so they are dropped here or every question
# would be matched on "how", "do" and "i".
_STOPWORDS = frozenset("""
a an and are as at be been but by can could did do does for from had has have how i if in into is it its
me my of on or our please should so than that the their them then there these they this to us was we were
what when where which who why will with would you your about also any get need want
""".split())
_TOKEN = re.compile(r"\w+", re.UNICODE)
_SYNONYMS = re.compile(r"\b(rfq|rfp|rft|sourcing|tender|quotation|proposal)\b", re.IGNORECASE)
_SYNONYM_TERMS = ("rfp", "rft", "rfq", "sourcing", "tender")


def build_tsquery(query: str) -> str:
    """OR query for to_tsquery('simple', ...): significant words only, no operators from user text."""
    words = [w.lower() for w in _TOKEN.findall(query or "")]
    terms = [w for w in words if w not in _STOPWORDS and len(w) > 1]
    if _SYNONYMS.search(query or ""):
        terms += list(_SYNONYM_TERMS)
    seen, ordered = set(), []
    for term in terms:
        if term not in seen:
            seen.add(term)
            ordered.append(term)
    return " | ".join(ordered)


@dataclass
class Candidate:
    page_id: str
    document_id: str
    page_number: int
    title: str
    region: str  # the target region this row was retrieved for
    doc_regions: List[str]
    doc_type: Optional[str]
    section_id: Optional[int]
    section_title: Optional[str]
    summary_en: Optional[str]
    keywords_en: List[str]
    cluster_id: Optional[str]
    rrf: float
    dense_rank: Optional[int]
    keyword_rank: Optional[int]
    dense_distance: Optional[float]
    extra: dict = field(default_factory=dict)


@dataclass
class CandidateSet:
    candidates: List[Candidate]
    per_region: Dict[str, int]
    dense_hits: Dict[str, int]
    keyword_hits: Dict[str, int]
    tsquery: str


_SQL = text("""
WITH r AS (SELECT unnest(CAST(:regions AS text[])) AS region),
dense AS (
    SELECT region, page_id, dist, row_number() OVER (PARTITION BY region ORDER BY dist) AS rank
    FROM r CROSS JOIN LATERAL (
        SELECT dp.id AS page_id, dp.embedding_v2 <=> CAST(:emb AS vector) AS dist
        FROM document_pages dp JOIN documents d ON d.id = dp.document_id
        WHERE d.status = 'active' AND d.regions && ARRAY[r.region] AND dp.embedding_v2 IS NOT NULL
        ORDER BY dp.embedding_v2 <=> CAST(:emb AS vector)
        LIMIT :n
    ) x
),
kw AS (
    SELECT region, page_id, row_number() OVER (PARTITION BY region ORDER BY score DESC) AS rank
    FROM r CROSS JOIN LATERAL (
        SELECT dp.id AS page_id, ts_rank_cd(dp.search_tsv, q.tsq) AS score
        FROM document_pages dp JOIN documents d ON d.id = dp.document_id,
             (SELECT to_tsquery('simple', :tsq) AS tsq) q
        WHERE :tsq <> '' AND d.status = 'active' AND d.regions && ARRAY[r.region] AND dp.search_tsv @@ q.tsq
        ORDER BY score DESC
        LIMIT :n
    ) y
),
fused AS (
    SELECT COALESCE(dense.region, kw.region) AS region, COALESCE(dense.page_id, kw.page_id) AS page_id,
           dense.rank AS dense_rank, kw.rank AS kw_rank, dense.dist AS dist,
           COALESCE(1.0 / (:rrf_k + dense.rank), 0) + COALESCE(1.0 / (:rrf_k + kw.rank), 0) AS rrf
    FROM dense FULL OUTER JOIN kw ON dense.region = kw.region AND dense.page_id = kw.page_id
)
SELECT f.region, f.rrf, f.dense_rank, f.kw_rank, f.dist,
       dp.id::text AS page_id, dp.document_id::text AS document_id, dp.page_number,
       d.title, d.regions AS doc_regions, d.doc_type,
       dp.section_id, dp.section_title, dp.summary_en, dp.keywords_en, dp.cluster_id::text AS cluster_id
FROM fused f
JOIN document_pages dp ON dp.id = f.page_id
JOIN documents d ON d.id = dp.document_id
ORDER BY f.region, f.rrf DESC, dp.id
""")


async def fetch_candidates(
    session: AsyncSession,
    query_embedding: Sequence[float],
    query_text: str,
    regions: Sequence[str],
    per_leg: int = PER_LEG,
) -> CandidateSet:
    tsquery = build_tsquery(query_text)
    # HNSW applies the region filter after the index scan. Iterative scanning keeps scanning until the
    # LIMIT is met, so a small region does not silently return fewer than `per_leg` rows.
    await session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
    result = await session.execute(_SQL, {
        "regions": list(regions),
        "emb": "[" + ",".join(str(v) for v in query_embedding) + "]",
        "tsq": tsquery,
        "n": per_leg,
        "rrf_k": RRF_K,
    })
    candidates: List[Candidate] = []
    for row in result:
        candidates.append(Candidate(
            page_id=row.page_id, document_id=row.document_id, page_number=row.page_number, title=row.title,
            region=row.region, doc_regions=list(row.doc_regions or []), doc_type=row.doc_type,
            section_id=row.section_id, section_title=row.section_title, summary_en=row.summary_en,
            keywords_en=list(row.keywords_en or []), cluster_id=row.cluster_id, rrf=float(row.rrf),
            dense_rank=row.dense_rank, keyword_rank=row.kw_rank,
            dense_distance=float(row.dist) if row.dist is not None else None,
        ))
    per_region = {r: sum(1 for c in candidates if c.region == r) for r in regions}
    return CandidateSet(
        candidates=candidates,
        per_region=per_region,
        dense_hits={r: sum(1 for c in candidates if c.region == r and c.dense_rank) for r in regions},
        keyword_hits={r: sum(1 for c in candidates if c.region == r and c.keyword_rank) for r in regions},
        tsquery=tsquery,
    )
