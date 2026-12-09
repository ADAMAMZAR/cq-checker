"""Measure the reranker alone: candidates -> rerank -> pages rated 2 or 3, scored against the golden pages.

Run from backend/:
    python -m evals.rerank_eval [--min-relevance 2] [--per-region 20]

Spends Gemini calls (one embedding and one rerank per question). Read-only on the database.
"""

import argparse
import asyncio
import sys
from collections import defaultdict

from app.db.session import close_engine, get_session_factory
from app.repositories.retrieval_v2 import fetch_candidates
from app.services import embeddings
from app.services.rag.interceptor import normalize_query
from app.services.rag.rerank import PER_REGION_CARDS, rerank
from app.services.rag.scope import earlier_question, resolve_scope, search_text
from evals import metrics
from evals.golden import load_golden
from evals.run_eval import EVALS_DIR, load_documents


def _mean(values):
    present = [v for v in values if v is not None]
    return round(sum(present) / len(present), 3) if present else None


async def run(min_relevance: int, per_region: int) -> int:
    sys.stdout.reconfigure(errors="replace")
    rows = [r for r in load_golden(str(EVALS_DIR / "golden.jsonl")) if not r.get("needs_review")]
    documents = await load_documents()
    stats = defaultdict(lambda: defaultdict(list))
    fallbacks, latencies, tokens = 0, [], 0
    print(f"{'id':5}{'category':20}{'cards':>6}{'kept':>5}{'ms':>6}  breadth    recall  precision  fallback")
    try:
        async with get_session_factory()() as session:
            for row in rows:
                scope = resolve_scope(row["query"])
                text_to_search = search_text(row["query"], row.get("history"))
                embedding = embeddings.embed_text(normalize_query(text_to_search))
                found = await fetch_candidates(session, embedding, text_to_search, scope.target_regions)
                result = await rerank(row["query"], found.candidates, scope.target_regions, per_region=per_region,
                                      earlier=earlier_question(row["query"], row.get("history")))
                kept_ids = {p for p, rel in result.relevance.items() if rel >= min_relevance}
                by_id = {c.page_id: c for c in found.candidates}
                kept = {(by_id[p].document_id, by_id[p].page_number) for p in kept_ids if p in by_id}
                expected, _ = metrics.expected_page_sets(row, documents)
                wanted = set().union(*expected.values()) if expected else set()
                recall = round(len(wanted & kept) / len(wanted), 3) if wanted else None
                precision = round(len(wanted & kept) / len(kept), 3) if kept and wanted else None
                fallbacks += result.fallback
                latencies.append(result.latency_ms)
                tokens += result.input_tokens
                cat = row["category"]
                stats[cat]["recall"].append(recall)
                stats[cat]["precision"].append(precision)
                stats[cat]["kept"].append(len(kept))
                print(f"{row['id']:5}{cat:20}{result.cards:>6}{len(kept):>5}{result.latency_ms:>6}  {result.breadth:10}"
                      f"{str(recall):>6}{str(precision):>10}  {'FALLBACK ' + (result.error or '') if result.fallback else '-'}")
    finally:
        await close_engine()
    print()
    for cat, s in stats.items():
        print(f"{cat:20} recall {_mean(s['recall'])}  precision {_mean(s['precision'])}  kept pages {_mean(s['kept'])}")
    allr = [v for s in stats.values() for v in s["recall"]]
    allp = [v for s in stats.values() for v in s["precision"]]
    ordered = sorted(latencies)
    print(f"\noverall recall {_mean(allr)} precision {_mean(allp)} | fallbacks {fallbacks}/{len(rows)} | "
          f"rerank ms p50 {ordered[len(ordered) // 2]} max {ordered[-1]} | input tokens {tokens}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--min-relevance", type=int, default=2, choices=(1, 2, 3))
    parser.add_argument("--per-region", type=int, default=PER_REGION_CARDS)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    return asyncio.run(run(args.min_relevance, args.per_region))


if __name__ == "__main__":
    sys.exit(main())
