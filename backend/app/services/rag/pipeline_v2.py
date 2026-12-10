"""Redesigned retrieval: scope -> embed -> per-region candidates -> rerank -> evidence selection.

Replaces `hybrid_search` when `retrieval="v2"` is passed to the orchestrator. The answer cache is
the orchestrator's job.
"""

import asyncio
from dataclasses import replace
from typing import List, Optional, Sequence, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.retrieval_v2 import fetch_candidates
from app.services import embeddings
from app.services.rag.interceptor import normalize_query
from app.services.rag.rerank import rerank
from app.services.rag.scope import REGION_ORDER, Scope, earlier_question, resolve_scope, search_text
from app.services.rag.selection import select_evidence
from app.services.rag.tracing import timed


def override_regions(scope: Scope, regions: Sequence[str]) -> Scope:
    """Scope with the regions chosen by a caller (the admin playground) instead of the resolved ones."""
    chosen = [r for r in REGION_ORDER if r in regions] or list(REGION_ORDER)
    return replace(scope, target_regions=chosen, mode="single" if len(chosen) == 1 else "multi", reason="override")


async def retrieve(
    session: AsyncSession,
    query: str,
    history: Optional[Sequence[dict]],
    trace: dict,
    regions: Optional[Sequence[str]] = None,
    embedding: Optional[List[float]] = None,
) -> Tuple[List[dict], Scope]:
    scope = resolve_scope(query)
    if regions:
        scope = override_regions(scope, regions)
    trace.update(
        detected_region=scope.detected_region, detected_lang=scope.detected_lang,
        target_regions=list(scope.target_regions), scope_reason=scope.reason, retrieval="v2",
    )
    text_to_search = search_text(query, history)
    if embedding is None:  # the caller passes one it has already made for a stand-alone question
        with timed(trace, "embed"):
            embedding = await asyncio.to_thread(embeddings.embed_text, normalize_query(text_to_search))
    with timed(trace, "search"):
        found = await fetch_candidates(session, embedding, text_to_search, scope.target_regions)
    with timed(trace, "rerank"):
        reranked = await rerank(query, found.candidates, scope.target_regions, earlier=earlier_question(query, history))
    with timed(trace, "select"):
        selection = await select_evidence(session, found, reranked, scope.target_regions)
    trace.update(
        candidates=found.per_region, rerank_fallback=reranked.fallback, rerank_error=reranked.error,
        breadth=reranked.breadth, rerank_cards=reranked.cards, rerank_input_tokens=reranked.input_tokens,
        rerank_output_tokens=reranked.output_tokens, pages_by_region=selection.pages_by_region,
        empty_regions=selection.empty_regions, expanded_pages=selection.expanded,
        collapsed_pages=selection.collapsed, budget_dropped_pages=selection.dropped_for_budget,
    )
    return selection.results, scope
