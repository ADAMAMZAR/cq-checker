"""Pure scoring functions for the RAG evaluation. No database or network."""

import math
import re
from typing import Dict, Iterable, List, Optional, Set, Tuple

from evals.golden import REGIONS

PageSet = Set[Tuple[str, int]]

_REGION_NAMES = {
    "MY": ("Malaysia", "馬來西亞", "马来西亚"),
    "AU": ("Australia", "澳洲", "澳大利亞", "Úc"),
    "TW": ("Taiwan", "台灣", "臺灣", "Đài Loan"),
    "VN": ("Vietnam", "Viet Nam", "Việt Nam", "越南"),
}
# A header is a region name alone on its line, or followed by a colon.
_HEADER_PATTERNS = {
    region: re.compile(
        r"^[\s#>*_\-\d.]*(?:" + "|".join(map(re.escape, names)) + r")"
        r"(?:\s*[(（][^)）\n]*[)）])?[\s*_]*(?:[:：]|$)",
        re.IGNORECASE | re.MULTILINE,
    )
    for region, names in _REGION_NAMES.items()
}


def header_regions(answer: str) -> List[str]:
    return [region for region, pattern in _HEADER_PATTERNS.items() if pattern.search(answer or "")]


def classify_layout(answer: str, routed_regions: List[str]) -> str:
    """Layout of a plain-text answer: region headers mean per_region.

    Without headers the text alone cannot tell single from unified, so the number
    of regions the system searched decides.
    """
    if header_regions(answer):
        return "per_region"
    return "single" if len(routed_regions) == 1 else "unified"


def layout_matches(answer: str, routed: List[str], expected_layout: str, expected_regions: List[str]) -> bool:
    """Whether the answer has the expected layout.

    A per-region answer must have a header for exactly the expected regions, so an
    answer that covers only one of four regions does not count.
    """
    if classify_layout(answer, routed) != expected_layout:
        return False
    if expected_layout == "per_region":
        return set(header_regions(answer)) == set(expected_regions)
    return True


def routed_regions(target_regions: Optional[List[str]]) -> List[str]:
    """Regions the current router searches. No filter means all of them."""
    if not target_regions:
        return list(REGIONS)
    return [r for r in target_regions if r in REGIONS]


def _matches(ref: dict, document: dict) -> bool:
    if ref.get("checksum"):
        return ref["checksum"] == document.get("checksum")
    return ref.get("title") == document.get("title")


def expected_page_sets(row: dict, documents: Dict[str, dict]) -> Tuple[Dict[str, PageSet], List[str]]:
    """Resolve golden page references to (document_id, page) pairs per region.

    Also returns the references that match no document, so that a typo shows up
    as an error instead of as low recall.
    """
    by_region: Dict[str, PageSet] = {}
    unresolved = []
    for region, refs in row.get("expected_pages", {}).items():
        pages: PageSet = set()
        for ref in refs:
            ids = [doc_id for doc_id, doc in documents.items() if _matches(ref, doc)]
            if not ids:
                unresolved.append(ref.get("checksum") or ref.get("title"))
            pages.update((doc_id, page) for doc_id in ids for page in ref["pages"])
        by_region[region] = pages
    return by_region, unresolved


def retrieved_page_set(retrieved: Iterable[dict]) -> PageSet:
    """Pages the answer had evidence for, including pages a cluster-collapsed page stands in for."""
    pages = {(item["document_id"], page) for item in retrieved for page in item["pages"]}
    pages |= {(c["document_id"], page) for item in retrieved for c in item.get("covers", []) for page in c["pages"]}
    return pages


def _ratio(part: int, whole: int) -> Optional[float]:
    return round(part / whole, 4) if whole else None


def score_retrieval(expected: Dict[str, PageSet], retrieved: PageSet) -> dict:
    wanted = {region: pages for region, pages in expected.items() if pages}
    all_expected = set().union(*wanted.values()) if wanted else set()
    recall = {region: _ratio(len(pages & retrieved), len(pages)) for region, pages in wanted.items()}
    return {
        "recall_by_region": recall,
        "recall": _ratio(len(all_expected & retrieved), len(all_expected)),
        "precision": _ratio(len(all_expected & retrieved), len(retrieved)) if all_expected else None,
        "region_coverage": _ratio(sum(1 for value in recall.values() if value), len(recall)),
    }


def citation_precision(sources: List[dict], expected: Dict[str, PageSet]) -> Optional[float]:
    """Share of cited (document, page) pairs that are expected pages."""
    all_expected = set().union(*expected.values()) if expected else set()
    cited = [(s.get("document_id"), s.get("page_number")) for s in sources]
    if not all_expected:
        return None
    return _ratio(sum(1 for pair in cited if pair in all_expected), len(cited))


def percentile(values: List[float], pct: float) -> Optional[float]:
    """Nearest-rank percentile."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(pct / 100 * len(ordered)) - 1)]


def _mean(values: Iterable) -> Optional[float]:
    present = [float(v) for v in values if v is not None]
    return round(sum(present) / len(present), 4) if present else None


def _spread(values: List) -> dict:
    present = [v for v in values if v is not None]
    return {"p50": percentile(present, 50), "p95": percentile(present, 95), "n": len(present)}


def summarize(rows: List[dict]) -> dict:
    """Aggregate scored rows. Rows marked invalid are counted but not scored."""
    valid = [r for r in rows if not r.get("invalid")]
    stages = sorted({stage for r in valid for stage in r.get("stage_ms", {})})
    categories = sorted({r["category"] for r in valid})
    quality = ("routing_correct", "recall", "precision", "region_coverage",
               "layout_correct", "citation_precision", "faithful", "hit_output_cap")
    return {
        "questions": len(rows),
        "scored": len(valid),
        "invalid": len(rows) - len(valid),
        **{name: _mean(r.get(name) for r in valid) for name in quality},
        "recall_by_region": {
            region: _mean(r.get("recall_by_region", {}).get(region) for r in valid) for region in REGIONS
        },
        "by_category": {
            category: {
                name: _mean(r.get(name) for r in valid if r["category"] == category) for name in quality
            }
            for category in categories
        },
        "ttft_ms": _spread([r.get("ttft_ms") for r in valid]),
        "total_ms": _spread([r.get("total_ms") for r in valid]),
        "stage_ms": {stage: _spread([r.get("stage_ms", {}).get(stage) for r in valid]) for stage in stages},
        "input_tokens": sum(r.get("input_tokens") or 0 for r in valid),
        "output_tokens": sum(r.get("output_tokens") or 0 for r in valid),
        "cost_usd": round(sum(r.get("cost_usd") or 0 for r in valid), 6),
    }
