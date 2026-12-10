"""Per-stage timing and routing trace for one chat request.

A trace is a plain dict that the orchestrator fills in place. Callers that want
to inspect it (the eval harness, tests) pass their own empty dict.
"""

import time
from contextlib import contextmanager
from typing import List

# Trace keys stored in chat_logs.trace; timings and tokens have their own columns.
LOGGED_KEYS = (
    "path", "detected_region", "detected_lang", "target_regions", "retrieved", "llm_error",
    "retrieval", "scope_reason", "breadth", "rerank_fallback", "rerank_error", "candidates",
    "pages_by_region", "empty_regions", "expanded_pages", "collapsed_pages", "budget_dropped_pages",
    "layout_decision", "layout_decided_by", "layout", "layout_violations", "layout_collapsed", "max_output_tokens", "cost_breakdown",
    "citations_removed",
)


def elapsed_ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


def record_stage(trace: dict, stage: str, start: float) -> None:
    trace.setdefault("stage_ms", {})[stage] = elapsed_ms(start)


@contextmanager
def timed(trace: dict, stage: str):
    start = time.monotonic()
    try:
        yield
    finally:
        record_stage(trace, stage, start)


def summarize_results(results: List[dict]) -> List[dict]:
    """IDs, page numbers and scores of the retrieved passages. Never page text."""
    return [
        {
            "document_id": str(r.get("document_id")),
            "pages": r.get("context_pages") or [r.get("page_number")],
            "seed_pages": r.get("seed_pages") or [r.get("page_number")],
            "region": r.get("region", "GENERAL"),
            "score": round(float(r.get("combined_score") or 0.0), 4),
            **({"covers": [{"document_id": str(c["document_id"]), "pages": [c["page"]]} for c in r["covers"]]}
               if r.get("covers") else {}),
        }
        for r in results
    ]


def logged_fields(trace: dict) -> dict:
    return {key: trace[key] for key in LOGGED_KEYS if key in trace}
