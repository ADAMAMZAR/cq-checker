"""Per-stage tracing and the evaluation switches on the RAG orchestrator."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import rag
from app.services.rag import orchestrator

ORCH = "app.services.rag.orchestrator"
RESULT = {
    "document_id": "d1", "title": "Manual", "page_number": 3, "seed_pages": [3],
    "context_pages": [2, 3, 4], "region": "AU", "combined_score": 0.91234,
    "parent_content": "SECRET PAGE TEXT", "file_url": "",
}
USAGE = ("", {"prompt_tokens": 10, "completion_tokens": 5})


async def _aiter(items):
    for item in items:
        yield item


@pytest.fixture
def pipeline():
    """Patch every external dependency of the orchestrator and expose the mocks."""
    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=AsyncMock())
    session_cm.__aexit__ = AsyncMock(return_value=None)
    mocks = MagicMock()
    mocks.find_cached = AsyncMock(return_value=None)
    mocks.call = AsyncMock()
    mocks.put = AsyncMock()
    mocks.log = AsyncMock()
    mocks.add_message = AsyncMock(return_value=MagicMock(id="m1"))
    mocks.recent = AsyncMock(return_value=[])
    mocks.search = AsyncMock(return_value=[RESULT])
    mocks.stream.side_effect = lambda messages: _aiter([("Hello", None), (" [1]", None), USAGE])
    mocks.call.return_value = ("Answer [1]", 10, 5)
    with patch(f"{ORCH}.get_session_factory", return_value=MagicMock(return_value=session_cm)), \
         patch("app.services.embeddings.embed_text", return_value=[0.1] * 1536), \
         patch("app.repositories.cache.CacheRepository.find_cached", mocks.find_cached), \
         patch("app.repositories.cache.CacheRepository.put", mocks.put), \
         patch("app.repositories.chat.ChatLogRepository.add", mocks.log), \
         patch("app.repositories.chat.ChatMessageRepository.add", mocks.add_message), \
         patch("app.repositories.chat.ChatMessageRepository.recent", mocks.recent), \
         patch(f"{ORCH}.hybrid_search", mocks.search), \
         patch(f"{ORCH}._iter_gemini_stream", mocks.stream), \
         patch(f"{ORCH}._call_gemini", mocks.call), \
         patch("app.config.settings.gemini_api_key", "g-test"):
        yield mocks


async def _stream(query="supplier registration in Australia", **kwargs):
    return [event async for event in rag.answer_query_stream(query, **kwargs)]


async def test_llm_path_records_stages_and_routing(pipeline):
    trace = {}
    await _stream(session_id="s1", trace=trace)

    assert trace["path"] == "llm"
    assert trace["target_regions"] == ["AU", "GENERAL"]
    assert set(trace["stage_ms"]) == {
        "interceptor", "embed", "cache_lookup", "search", "history_load",
        "llm_ttft", "llm_total", "cache_write", "history_write",
    }
    assert trace["retrieved"] == [
        {"document_id": "d1", "pages": [2, 3, 4], "seed_pages": [3], "region": "AU", "score": 0.9123}
    ]
    assert (trace["input_tokens"], trace["output_tokens"]) == (10, 5)
    assert 0 <= trace["ttft_ms"] <= trace["total_ms"]


async def test_log_row_gets_timings_and_no_page_text(pipeline):
    await _stream()

    logged = pipeline.log.await_args.kwargs
    assert logged["ttft_ms"] is not None
    assert "search" in logged["stage_ms"]
    assert logged["trace"]["path"] == "llm"
    assert "SECRET PAGE TEXT" not in json.dumps(logged["trace"])
    assert logged["latency_ms"] >= 0


async def test_non_stream_request_has_no_ttft(pipeline):
    trace = {}
    await rag.answer_query("supplier registration", trace=trace)

    assert trace["path"] == "llm"
    assert "ttft_ms" not in trace
    assert "llm_total" in trace["stage_ms"]
    assert pipeline.log.await_args.kwargs["ttft_ms"] is None


async def test_cache_path(pipeline):
    pipeline.find_cached.return_value = MagicMock(cached_response="Cached", id=None, query_text="q")
    trace = {}
    await _stream(trace=trace)

    assert trace["path"] == "cache"
    assert trace["ttft_ms"] is not None
    pipeline.stream.assert_not_called()


async def test_interceptor_path(pipeline):
    trace = {}
    await _stream("where is the portal link", trace=trace)

    assert trace["path"] == "interceptor"
    assert trace["ttft_ms"] is not None
    assert set(trace["stage_ms"]) == {"interceptor"}
    pipeline.search.assert_not_awaited()


@pytest.mark.parametrize("stream", [True, False])
async def test_llm_failure_is_recorded_as_fallback(pipeline, stream):
    pipeline.stream.side_effect = RuntimeError("quota")
    pipeline.call.side_effect = RuntimeError("quota")
    trace = {}
    if stream:
        await _stream(trace=trace)
    else:
        await rag.answer_query("supplier registration", trace=trace)

    assert trace["path"] == "fallback"
    assert trace["llm_error"] == "RuntimeError"


async def test_no_results_is_fallback_without_error(pipeline):
    pipeline.search.return_value = []
    trace = {}
    await _stream(trace=trace)

    assert trace["path"] == "fallback"
    assert "llm_error" not in trace


async def test_log_write_failure_still_returns_the_answer(pipeline):
    pipeline.log.side_effect = RuntimeError("column does not exist")
    events = await _stream()

    assert events[-1]["done"] is True
    assert events[-1]["answer"].startswith("Hello")


async def test_use_cache_false_never_touches_the_cache(pipeline):
    await _stream(use_cache=False)

    pipeline.find_cached.assert_not_awaited()
    pipeline.put.assert_not_awaited()
    pipeline.log.assert_awaited_once()


@pytest.mark.parametrize("stream", [True, False])
async def test_persist_false_writes_nothing(pipeline, stream):
    if stream:
        await _stream(session_id="s1", persist=False)
    else:
        await rag.answer_query("supplier registration", session_id="s1", persist=False)

    pipeline.put.assert_not_awaited()
    pipeline.log.assert_not_awaited()
    pipeline.add_message.assert_not_awaited()


async def test_history_argument_replaces_stored_history(pipeline):
    history = [{"role": "user", "content": f"turn {i}"} for i in range(8)]
    await _stream(session_id="s1", history=history, persist=False)

    messages = pipeline.stream.call_args.args[0]
    assert [m["content"] for m in messages[1:-1]] == [f"turn {i}" for i in range(2, 8)]
    pipeline.recent.assert_not_awaited()


async def test_prepare_without_trace_still_works(pipeline):
    cached, results, messages, embedding = await orchestrator._prepare("supplier registration", None)

    assert cached is None and results and messages and embedding


async def test_retrieval_reports_the_pages_placed_in_context():
    seed = MagicMock(page_id="p", page_content="seed", page_number=3, document_id="d1", title="T",
                     region="AU", file_url="", content_type="", combined_score=0.5)
    window = [MagicMock(page_id=str(n), page_content=text, page_number=n, document_id="d1")
              for n, text in ((2, "two"), (3, "three"), (4, "  "), (6, "six"))]
    session = AsyncMock()
    session.execute.side_effect = [[seed], window]

    results = await orchestrator.hybrid_search(session, [0.1] * 1536, "query")

    assert results[0]["context_pages"] == [2, 3, 6]
