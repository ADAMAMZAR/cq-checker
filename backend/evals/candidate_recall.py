"""How good is the candidate set, before any reranking?

Run from backend/:
    python -m evals.candidate_recall [--per-leg 25]

For each reviewed golden question this resolves the scope, runs the per-region candidate query
and reports how many dense and keyword hits each region produced and what share of the expected
pages appear anywhere among the candidates. That share is the ceiling for everything downstream:
a reranker cannot pick a page it was never shown. Read-only.
"""

import argparse
import asyncio
import sys
from collections import defaultdict

from app.db.session import close_engine, get_session_factory
from app.repositories.retrieval_v2 import PER_LEG, fetch_candidates
from app.services import embeddings
from app.services.rag.interceptor import normalize_query
from app.services.rag.scope import resolve_scope, search_text
from evals import metrics
from evals.golden import load_golden
from evals.run_eval import EVALS_DIR, load_documents


def _mean(values):
    present = [v for v in values if v is not None]
    return round(sum(present) / len(present), 3) if present else None


async def run(per_leg: int) -> int:
    sys.stdout.reconfigure(errors="replace")  # Chinese and Vietnamese queries on a cp1252 console
    rows = [r for r in load_golden(str(EVALS_DIR / "golden.jsonl")) if not r.get("needs_review")]
    documents = await load_documents()
    by_category = defaultdict(list)
    zero_keyword = 0
    print(f"{'id':5}{'category':20}{'regions':12}{'cands':>6}{'kw/region':>14}{'cand.recall':>13}  tsquery")
    try:
        async with get_session_factory()() as session:
            for row in rows:
                scope = resolve_scope(row["query"])
                text_to_search = search_text(row["query"], row.get("history"))
                embedding = embeddings.embed_text(normalize_query(text_to_search))
                found = await fetch_candidates(session, embedding, text_to_search, scope.target_regions, per_leg)
                expected, _ = metrics.expected_page_sets(row, documents)
                wanted = set().union(*expected.values()) if expected else set()
                have = {(c.document_id, c.page_number) for c in found.candidates}
                recall = round(len(wanted & have) / len(wanted), 3) if wanted else None
                by_category[row["category"]].append(recall)
                kw = "/".join(str(found.keyword_hits[r]) for r in scope.target_regions)
                zero_keyword += sum(1 for r in scope.target_regions if not found.keyword_hits[r])
                print(f"{row['id']:5}{row['category']:20}{','.join(scope.target_regions):12}{len(found.candidates):>6}"
                      f"{kw:>14}{str(recall):>13}  {found.tsquery[:60]}")
    finally:
        await close_engine()
    print("\ncandidate recall by category:", {c: _mean(v) for c, v in by_category.items()})
    print("overall:", _mean([v for vals in by_category.values() for v in vals]), "| regions with zero keyword hits:", zero_keyword)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--per-leg", type=int, default=PER_LEG)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    return asyncio.run(run(args.per_leg))


if __name__ == "__main__":
    sys.exit(main())
