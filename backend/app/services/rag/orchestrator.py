import asyncio
import logging
import time
from typing import List, Optional, Tuple

from app.config import settings
from app.db.session import get_session_factory
from app.repositories.cache import CacheRepository
from app.repositories.chat import ChatLogRepository, ChatMessageRepository
from app.repositories.retrieval import hybrid_search
from app.services import embeddings
from app.services.pricing import cost_usd, estimate_embedding_cost
from app.services.region_router import classify_query_intent
from app.services.rag import answer_cache
from app.services.rag.scope import earlier_question, resolve_scope
from app.services.timezones import to_malaysia
from app.services.rag.interceptor import SYSTEM_PROMPT, _check_fast_rule_interceptor, normalize_query
from app.services.rag.citations import _build_context, _reindex_citations
from app.services.rag.client import (
    _calculate_cost,
    _call_gemini,
    _fallback_answer,
    _iter_gemini_stream,
    STREAM_MAX_OUTPUT_TOKENS,
    V2_MAX_OUTPUT_TOKENS,
)
from app.services.rag.layout import Event, MarkerParser, collapse_if_identical, decide_layout, foreign_sources
from app.services.rag.prompt_v2 import build_evidence, build_system_prompt
from app.services.rag.tracing import logged_fields, record_stage, summarize_results, timed
from app.services.rag import pipeline_v2

logger = logging.getLogger(__name__)


def latency(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


async def _append_history(factory, session_id: str, role: str, content: str, sources: Optional[List[dict]] = None):
    async with factory() as session:
        return await ChatMessageRepository(session).add(session_id, role, content, sources=sources)


async def _load_history(factory, session_id: str, limit: int = 6) -> List[dict]:
    async with factory() as session:
        msgs = await ChatMessageRepository(session).recent(session_id, limit=limit)
    return [{"role": m.role, "content": m.content} for m in msgs]


async def _log(
    factory,
    query: str,
    in_t: int,
    out_t: int,
    cost: float,
    cache_hit: bool,
    latency_ms: int,
    cached_query_id=None,
    cached_query_text=None,
    trace: Optional[dict] = None,
) -> None:
    trace = trace or {}
    try:
        async with factory() as session:
            await ChatLogRepository(session).add(
                query, in_t, out_t, cost, cache_hit=cache_hit, latency_ms=latency_ms,
                cached_query_id=cached_query_id, cached_query_text=cached_query_text,
                ttft_ms=trace.get("ttft_ms"), stage_ms=trace.get("stage_ms"),
                trace=logged_fields(trace) or None,
            )
    except Exception as e:
        logger.error(f"Failed to write chat log: {e}")


def _cache_hit(hit, trace: dict):
    trace["path"] = "cache"
    return {
        "response": hit.cached_response, "id": hit.id, "query_text": hit.query_text,
        "sources": hit.sources or [], "layout": hit.layout,
    }


async def _open_cache(
    factory, query: str, history: Optional[List[dict]], use_cache: bool, trace: dict,
    *, retrieval: str, regions, language: str,
):
    """The key to read with, and the stored answer for it if there is one.

    A follow-up that leans on an earlier question is never looked up. An answer is stored only for a
    question asked without any history, so one user's conversation cannot shape another's answer.
    """
    if not use_cache or earlier_question(query, history) is not None:
        return None, None
    with timed(trace, "cache_lookup"):
        key = await answer_cache.make_key(factory, query, retrieval=retrieval, regions=regions, language=language)
        hit = await answer_cache.find_exact(factory, key) if key else None
    if key and not history:
        trace["_cache_key"] = key
    return key, hit


async def _prepare_v2(
    query: str, session_id: Optional[str], history: Optional[List[dict]], trace: dict, use_cache: bool,
):
    """Redesigned retrieval. The answer cache is checked before embedding (exact) and before search (similar)."""
    factory = get_session_factory()
    if history is None and session_id:
        with timed(trace, "history_load"):
            history = await _load_history(factory, session_id, limit=6)
    asked = resolve_scope(query)
    key, hit = await _open_cache(
        factory, query, history, use_cache, trace,
        retrieval="v2", regions=asked.target_regions, language=asked.detected_lang,
    )
    embedding = None
    if key and not hit:
        with timed(trace, "embed"):
            embedding = await asyncio.to_thread(embeddings.embed_text, normalize_query(query))
        hit = await answer_cache.find_similar(factory, key, embedding)
    if hit:
        trace.update(retrieval="v2", target_regions=list(asked.target_regions), detected_lang=asked.detected_lang)
        return _cache_hit(hit, trace), [], None, embedding or []
    async with factory() as session:
        results, scope = await pipeline_v2.retrieve(session, query, history, trace, embedding=embedding)
    trace["retrieved"] = summarize_results(results)
    logger.info(f"RAG v2 retrieved {len(results)} passages for '{query}' (regions {scope.target_regions}, {scope.reason})")
    decision = decide_layout(results, scope.target_regions)
    trace["_v2"] = {
        "decision": decision, "language": scope.detected_lang,
        "foreign": foreign_sources(results, scope.target_regions),
    }
    trace.update(layout_decision=decision.layout, layout_decided_by=decision.decided_by,
                 max_output_tokens=V2_MAX_OUTPUT_TOKENS)
    messages = None
    if settings.gemini_api_key and results:
        messages = [{"role": "system", "content": build_system_prompt(decision, scope)}]
        messages.extend((history or [])[-6:])
        messages.append({
            "role": "user",
            "content": f"Question: {query}\n\nRelevant passages:\n{build_evidence(results, decision)}",
        })
    return None, results, messages, embedding or []


def _new_parser(trace: dict) -> Optional[MarkerParser]:
    plan = trace.get("_v2")
    return MarkerParser(plan["decision"], plan["language"], plan.get("foreign", {})) if plan else None


def _finish_parser(parser: MarkerParser, trace: dict) -> Tuple[str, bool]:
    """The answer the user keeps, and whether it was collapsed from per-region sections to one."""
    collapsed = collapse_if_identical(parser)
    trace.update(layout=parser.layout or "UNKNOWN", layout_violations=parser.violations or None,
                 layout_collapsed=bool(collapsed), citations_removed=parser.removed_citations or None)
    return (collapsed, True) if collapsed else (parser.text, False)


async def _prepare(
    query: str,
    session_id: Optional[str],
    *,
    history: Optional[List[dict]] = None,
    use_cache: bool = True,
    trace: Optional[dict] = None,
    retrieval: str = "v1",
):
    """Shared front-half: fast interceptor -> embed -> cache check -> retrieval -> build LLM messages.

    ``retrieval="v2"`` swaps in the redesigned retrieval (scope, per-region candidates, rerank, selection).
    """
    trace = {} if trace is None else trace
    with timed(trace, "interceptor"):
        intercepted = _check_fast_rule_interceptor(query)
    if intercepted:
        trace["path"] = "interceptor"
        return {
            "response": intercepted["answer"],
            "id": None,
            "query_text": query,
            "sources": [],
            "layout": None,
        }, [], None, []

    if retrieval == "v2":
        return await _prepare_v2(query, session_id, history, trace, use_cache)

    factory = get_session_factory()
    intent = classify_query_intent(query)
    for name in ("detected_region", "detected_lang", "target_regions"):
        trace[name] = intent[name]

    if history is None and session_id:
        with timed(trace, "history_load"):
            history = await _load_history(factory, session_id, limit=6)
    key, hit = await _open_cache(
        factory, query, history, use_cache, trace,
        retrieval="v1", regions=intent["target_regions"], language=intent["detected_lang"],
    )
    if hit:
        return _cache_hit(hit, trace), [], None, []

    with timed(trace, "embed"):
        query_embedding = await asyncio.to_thread(embeddings.embed_text, normalize_query(query))
    if key:
        hit = await answer_cache.find_similar(factory, key, query_embedding)
        if hit:
            return _cache_hit(hit, trace), [], None, query_embedding

    async with factory() as session:
        with timed(trace, "search"):
            results = await hybrid_search(
                session, query_embedding, query, k=3, window_size=5,
                target_regions=intent["target_regions"],
            )
        trace["retrieved"] = summarize_results(results)
        result_summary = [(r['title'], f"pages {r.get('page_number_start')}-{r.get('page_number_end')}", r.get('region', 'GENERAL')) for r in results]
        logger.info(f"RAG retrieved {len(results)} windowed passages for '{query}' (Region Intent: {intent['detected_region']}): {result_summary}")
        for idx, r in enumerate(results):
            logger.info(f"Passage {idx+1} ({r['title']} p.{r['page_number']} [{r.get('region', 'GENERAL')}]): {(r.get('parent_content') or '')[:150]}")

    messages = None
    if settings.gemini_api_key and results:
        system_content = SYSTEM_PROMPT + (
            f"\n\n[ROUTING DIRECTIVE]: Target Region = '{intent['detected_region']}'. "
            f"Mandatory Output Language = '{intent['output_lang_name']}'. "
            f"If query is in English, reply in English prioritizing {intent['detected_region']} guidelines."
        )
        messages = [{"role": "system", "content": system_content}]
        messages.extend((history or [])[-6:])
        messages.append({
            "role": "user",
            "content": f"Question: {query}\n\nRelevant passages:\n{_build_context(results)}",
        })
    return None, results, messages, query_embedding


def _worth_caching(trace: dict, out_tokens: int, streaming: bool) -> bool:
    """Only a complete model answer built on reranked evidence is kept."""
    cap = trace.get("max_output_tokens") or (STREAM_MAX_OUTPUT_TOKENS if streaming else 1200)
    return (
        trace.get("path") == "llm" and not trace.get("rerank_fallback")
        and not trace.get("layout_violations") and out_tokens < cap
    )


def _request_cost(query: str, generation: float, trace: dict) -> float:
    """Everything one answer cost: generation, the rerank call and the question's embedding."""
    parts = {
        "generation": generation,
        "rerank": cost_usd(
            settings.gemini_chat_model, trace.get("rerank_input_tokens") or 0, trace.get("rerank_output_tokens") or 0,
        ),
        "embedding": estimate_embedding_cost([query]) if "embed" in trace.get("stage_ms", {}) else 0.0,
    }
    trace["cost_breakdown"] = {name: round(value, 8) for name, value in parts.items()}
    return sum(parts.values())


async def _finalize(
    factory,
    query: str,
    answer: str,
    query_embedding: List[float],
    in_tokens: int,
    out_tokens: int,
    cost: float,
    cache_hit: bool,
    start: float,
    session_id: Optional[str],
    cached_query_id=None,
    cached_query_text=None,
    sources: Optional[List[dict]] = None,
    *,
    trace: dict,
    use_cache: bool = True,
    persist: bool = True,
    streaming: bool = False,
):
    """Shared back-half: write cache (on miss), append history, cost log. Returns assistant message ID."""
    key = trace.get("_cache_key")
    if persist and use_cache and not cache_hit and key and query_embedding and _worth_caching(trace, out_tokens, streaming):
        with timed(trace, "cache_write"):
            await answer_cache.store(factory, key, query, answer, query_embedding, sources, trace.get("layout"))
    # Taken before the history writes so latency_ms keeps its original meaning.
    latency_ms = latency(start)
    trace.update(total_ms=latency_ms, input_tokens=in_tokens, output_tokens=out_tokens, cost_usd=cost)
    assistant_msg_id = None
    try:
        if persist and session_id:
            with timed(trace, "history_write"):
                await _append_history(factory, session_id, "user", query)
                assistant_msg = await _append_history(factory, session_id, "assistant", answer, sources=sources)
            assistant_msg_id = str(assistant_msg.id) if assistant_msg else None
    finally:
        # Cached and intercepted answers reach a streaming client only after these writes.
        if streaming:
            trace.setdefault("ttft_ms", latency(start))
        if persist:
            await _log(factory, query, in_tokens, out_tokens, cost,
                       cache_hit=cache_hit, latency_ms=latency_ms,
                       cached_query_id=cached_query_id, cached_query_text=cached_query_text,
                       trace=trace)
    return assistant_msg_id


async def _generate(messages: Optional[List[dict]], results: List[dict], trace: dict) -> tuple:
    if messages:
        try:
            parser = _new_parser(trace)
            with timed(trace, "llm_total"):
                if parser:
                    answer, in_tokens, out_tokens = await _call_gemini(messages, V2_MAX_OUTPUT_TOKENS)
                    parser.feed(answer)
                    parser.finish()
                    answer, _ = _finish_parser(parser, trace)
                else:
                    answer, in_tokens, out_tokens = await _call_gemini(messages)
            cost = _calculate_cost(in_tokens, out_tokens)
            trace["path"] = "llm"
            return answer, in_tokens, out_tokens, cost
        except Exception as e:
            trace["llm_error"] = type(e).__name__
            logger.warning(f"Gemini chat failed ({e}) — using grounded fallback.")
    trace["path"] = "fallback"
    answer = _fallback_answer(results)
    return answer, 0, 0, 0.0


def _build_debug_tracing(results: List[dict], messages: Optional[List[dict]], sources: List[dict]) -> dict:
    chunks_tracing = []
    for idx, r in enumerate(results, 1):
        p_start = r.get("page_number_start", r.get("page_number"))
        p_end = r.get("page_number_end", r.get("page_number"))
        p_label = f"pages {p_start}-{p_end}" if p_start != p_end else f"page {p_start}"
        chunks_tracing.append({
            "chunk_index": idx,
            "document_title": r.get("title", ""),
            "region": r.get("region", "GENERAL"),
            "page_range": p_label,
            "combined_score": round(float(r.get("combined_score", 0.0)), 4),
            "content_snippet": r.get("parent_content") or r.get("page_content") or "",
        })

    prompt_context = None
    if messages and len(messages) > 0:
        prompt_context = messages[-1].get("content", "")

    return {
        "retrieved_chunks_count": len(results),
        "postgres_chunks": chunks_tracing,
        "prompt_context_fed_to_gemini": prompt_context,
        "citation_mapping": [
            {
                "citation": f"[{i+1}]",
                "title": s["title"],
                "page_number": s["page_number"],
            }
            for i, s in enumerate(sources or [])
        ],
    }


async def answer_query(
    query: str,
    session_id: Optional[str] = None,
    *,
    history: Optional[List[dict]] = None,
    use_cache: bool = True,
    persist: bool = True,
    trace: Optional[dict] = None,
    retrieval: str = "v1",
    include_debug: Optional[bool] = None,
) -> dict:
    """Run the full RAG pipeline. Returns a dict for ChatResponse.

    The keyword-only arguments are for evaluation: ``history`` replaces the stored
    session history, ``use_cache=False`` bypasses the answer cache,
    ``persist=False`` writes nothing, ``trace`` is filled with timings, and
    ``include_debug`` adds the retrieved text and prompt context (default: the setting, off).
    """
    debug = settings.rag_debug_tracing if include_debug is None else include_debug
    start = time.monotonic()
    trace = {} if trace is None else trace
    factory = get_session_factory()
    cached_info, results, messages, query_embedding = await _prepare(
        query, session_id, history=history, use_cache=use_cache, trace=trace, retrieval=retrieval,
    )

    if cached_info is not None:
        answer, final_sources = cached_info["response"], cached_info["sources"]
        msg_id = await _finalize(factory, query, answer, query_embedding, 0, 0, 0.0,
                        cache_hit=True, start=start, session_id=session_id,
                        cached_query_id=cached_info["id"], cached_query_text=cached_info["query_text"],
                        sources=final_sources, trace=trace, use_cache=use_cache, persist=persist)
        return {
            "answer": answer,
            "sources": final_sources,
            "cost_usd": 0.0,
            "cache_hit": True,
            "session_id": session_id,
            "message_id": msg_id,
            **({"debug_tracing": _build_debug_tracing([], None, final_sources)} if debug else {}),
        }

    answer, in_tokens, out_tokens, cost = await _generate(messages, results, trace)
    reindexed_answer, final_sources = _reindex_citations(answer, results)
    cost = _request_cost(query, cost, trace)
    msg_id = await _finalize(factory, query, reindexed_answer, query_embedding, in_tokens, out_tokens,
                    cost, cache_hit=False, start=start, session_id=session_id,
                    sources=final_sources, trace=trace, use_cache=use_cache, persist=persist)

    return {
        "answer": reindexed_answer,
        "sources": final_sources,
        "cost_usd": round(cost, 6),
        "cache_hit": False,
        "session_id": session_id,
        "message_id": msg_id,
        **({"debug_tracing": _build_debug_tracing(results, messages, final_sources)} if debug else {}),
    }


async def answer_query_stream(
    query: str,
    session_id: Optional[str] = None,
    *,
    history: Optional[List[dict]] = None,
    use_cache: bool = True,
    persist: bool = True,
    trace: Optional[dict] = None,
    retrieval: str = "v1",
    include_debug: Optional[bool] = None,
):
    """Run the full RAG pipeline and yield SSE event dicts. Keyword arguments as in ``answer_query``."""
    debug = settings.rag_debug_tracing if include_debug is None else include_debug
    start = time.monotonic()
    trace = {} if trace is None else trace
    factory = get_session_factory()
    cached_info, results, messages, query_embedding = await _prepare(
        query, session_id, history=history, use_cache=use_cache, trace=trace, retrieval=retrieval,
    )

    if cached_info is not None:
        answer, final_sources = cached_info["response"], cached_info["sources"]
        msg_id = await _finalize(factory, query, answer, query_embedding, 0, 0, 0.0,
                        cache_hit=True, start=start, session_id=session_id,
                        cached_query_id=cached_info["id"], cached_query_text=cached_info["query_text"],
                        sources=final_sources, trace=trace, use_cache=use_cache, persist=persist, streaming=True)
        yield {"delta": answer}
        final = {"done": True, "answer": answer, "sources": final_sources, "cost_usd": 0.0,
                 "cache_hit": True, "session_id": session_id, "message_id": msg_id}
        if cached_info["layout"]:
            final.update(layout=cached_info["layout"], collapsed=False)
        if debug:
            final["debug_tracing"] = _build_debug_tracing([], None, final_sources)
        yield final
        return

    in_tokens = 0
    out_tokens = 0
    if messages:
        llm_start = time.monotonic()
        try:
            parts = []
            parser = _new_parser(trace)
            stream = _iter_gemini_stream(messages, V2_MAX_OUTPUT_TOKENS) if parser else _iter_gemini_stream(messages)
            async for text, usage in stream:
                if usage:
                    in_tokens = int(usage.get("prompt_tokens", 0))
                    out_tokens = int(usage.get("completion_tokens", 0))
                    continue
                for event in (parser.feed(text) if parser else [Event("text", text=text)]):
                    if event.kind == "text":
                        if not parts:
                            record_stage(trace, "llm_ttft", llm_start)
                        trace.setdefault("ttft_ms", latency(start))
                        parts.append(event.text)
                        yield {"delta": event.text}
                    else:
                        yield {event.kind: event.value}
            if parser:
                for event in parser.finish():
                    if event.kind == "text":
                        trace.setdefault("ttft_ms", latency(start))
                        parts.append(event.text)
                        yield {"delta": event.text}
                    else:
                        yield {event.kind: event.value}
                answer, _ = _finish_parser(parser, trace)
            else:
                answer = "".join(parts)
            trace["path"] = "llm"
            record_stage(trace, "llm_total", llm_start)
        except Exception as e:
            logger.warning(f"Gemini stream failed ({e}) — using grounded fallback.")
            trace.update(path="fallback", llm_error=type(e).__name__)
            record_stage(trace, "llm_total", llm_start)
            answer = _fallback_answer(results)
            trace.setdefault("ttft_ms", latency(start))
            yield {"delta": answer}
    else:
        trace["path"] = "fallback"
        answer = _fallback_answer(results)
        trace.setdefault("ttft_ms", latency(start))
        yield {"delta": answer}

    reindexed_answer, final_sources = _reindex_citations(answer, results)
    cost = _request_cost(query, _calculate_cost(in_tokens, out_tokens), trace)
    msg_id = await _finalize(factory, query, reindexed_answer, query_embedding, in_tokens, out_tokens,
                    cost, cache_hit=False, start=start, session_id=session_id,
                    sources=final_sources, trace=trace, use_cache=use_cache, persist=persist, streaming=True)
    final = {"done": True, "answer": reindexed_answer, "sources": final_sources, "cost_usd": round(cost, 6),
             "cache_hit": False, "session_id": session_id, "message_id": msg_id}
    if debug:
        final["debug_tracing"] = _build_debug_tracing(results, messages, final_sources)
    if trace.get("layout"):
        final.update(layout=trace["layout"], collapsed=trace.get("layout_collapsed", False))
    yield final


async def clear_cache() -> int:
    factory = get_session_factory()
    async with factory() as session:
        return await CacheRepository(session).clear_all()


async def get_history(session_id: str) -> List[dict]:
    factory = get_session_factory()
    async with factory() as session:
        msgs = await ChatMessageRepository(session).recent(session_id, limit=50)
    return [
        {
            "id": str(m.id),
            "role": m.role,
            "content": m.content,
            "sources": m.sources or [],
            "created_at": to_malaysia(m.created_at).strftime("%d/%m/%Y, %H:%M:%S") if m.created_at else None,
            "feedback_rating": getattr(m, "feedback_rating", None),
        }
        for m in msgs
    ]
