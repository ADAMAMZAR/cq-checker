"""The answer cache: what separates two cache entries, and which requests may read or write it."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.rag import answer_cache, orchestrator

ORCH = "app.services.rag.orchestrator"
HISTORY = [{"role": "user", "content": "How do I register as a supplier?"}, {"role": "assistant", "content": "..."}]


@asynccontextmanager
async def _session():
    yield MagicMock()


def _factory():
    return _session()


async def _key(query="How do I register?", regions=("MY",), language="en", retrieval="v2", version=1):
    with patch.object(answer_cache.CacheRepository, "corpus_version", AsyncMock(return_value=version)):
        return await answer_cache.make_key(_factory, query, retrieval=retrieval, regions=list(regions), language=language)


@pytest.mark.asyncio
async def test_regions_language_pipeline_and_corpus_version_separate_entries():
    base = await _key()
    assert await _key(query="how do i register") == base  # same question, different wording of the same words
    for other in (
        await _key(regions=("TW",)), await _key(regions=("MY", "AU")), await _key(language="vi"),
        await _key(retrieval="v1"), await _key(version=2),
    ):
        assert other.scope != base.scope
    assert (await _key(regions=("AU", "MY"))).scope == (await _key(regions=("MY", "AU"))).scope


@pytest.mark.asyncio
async def test_without_the_migration_the_cache_is_off_not_broken():
    with patch.object(answer_cache.CacheRepository, "corpus_version", AsyncMock(side_effect=RuntimeError("no table"))):
        assert await answer_cache.make_key(_factory, "q", retrieval="v2", regions=["MY"], language="en") is None


@pytest.mark.asyncio
async def test_a_zero_threshold_turns_similar_matching_off():
    with patch.object(answer_cache.settings, "query_cache_semantic_threshold", 0), \
            patch.object(answer_cache.CacheRepository, "find_cached", AsyncMock()) as find:
        assert await answer_cache.find_similar(_factory, answer_cache.CacheKey("s", "q"), [0.0]) is None
    find.assert_not_called()


async def _open(query, history):
    trace = {}
    with patch.object(orchestrator.answer_cache, "make_key", AsyncMock(return_value=answer_cache.CacheKey("s", "q"))), \
            patch.object(orchestrator.answer_cache, "find_exact", AsyncMock(return_value=None)) as find:
        key, _ = await orchestrator._open_cache(
            _factory, query, history, True, trace, retrieval="v2", regions=["VN"], language="en",
        )
    return key, find, trace


@pytest.mark.asyncio
async def test_a_follow_up_never_reads_or_writes():
    key, find, trace = await _open("And in Vietnam?", HISTORY)
    assert key is None and "_cache_key" not in trace
    find.assert_not_called()


@pytest.mark.asyncio
async def test_a_new_topic_inside_a_conversation_reads_but_does_not_write():
    key, find, trace = await _open("How can a supplier reset the Ariba Network password?", HISTORY)
    assert key is not None and "_cache_key" not in trace
    find.assert_called_once()


@pytest.mark.asyncio
async def test_a_first_question_reads_and_may_be_written():
    key, _, trace = await _open("How can a supplier reset the Ariba Network password?", [])
    assert trace["_cache_key"] == key


@pytest.mark.parametrize("trace, out_tokens, kept", [
    ({"path": "llm"}, 100, True),
    ({"path": "fallback"}, 0, False),
    ({"path": "llm", "rerank_fallback": True}, 100, False),
    ({"path": "llm", "layout_violations": ["missing_layout_marker"]}, 100, False),
    ({"path": "llm"}, 768, False),  # cut off at the streaming limit
    ({"path": "llm", "max_output_tokens": 2500}, 900, True),
])
def test_only_complete_reranked_model_answers_are_kept(trace, out_tokens, kept):
    assert orchestrator._worth_caching(trace, out_tokens, streaming=True) is kept


@pytest.mark.asyncio
async def test_a_hit_returns_the_stored_answer_sources_and_layout_without_retrieval():
    sources = [{"title": "Guide", "page_number": 3}]
    hit = MagicMock(cached_response="Stored [1]", id="c1", query_text="q", sources=sources, layout="UNIFIED")
    with patch(f"{ORCH}.get_session_factory", return_value=_factory), \
            patch.object(orchestrator.answer_cache, "make_key", AsyncMock(return_value=answer_cache.CacheKey("s", "q"))), \
            patch.object(orchestrator.answer_cache, "find_exact", AsyncMock(return_value=hit)), \
            patch(f"{ORCH}.embeddings.embed_text") as embed, \
            patch(f"{ORCH}.pipeline_v2.retrieve", AsyncMock()) as retrieve:
        events = [e async for e in orchestrator.answer_query_stream("How do I register?", retrieval="v2", persist=False)]
    done = events[-1]
    assert (done["answer"], done["sources"], done["layout"], done["cache_hit"]) == ("Stored [1]", sources, "UNIFIED", True)
    assert "debug_tracing" not in done
    embed.assert_not_called()
    retrieve.assert_not_called()
