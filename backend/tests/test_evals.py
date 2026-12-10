"""Golden-set validation, scoring, and the harness run against a mocked pipeline."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from evals import export_candidates, metrics, run_eval
from evals.golden import load_golden, validate_row


async def _aiter(items):
    for item in items:
        yield item


def _row(**overrides):
    row = {
        "id": "q1", "query": "How to register in Australia?", "category": "single_region",
        "expected_regions": ["AU"], "expected_layout": "single",
        "expected_pages": {"AU": [{"checksum": "abc", "title": "Guide", "pages": [3, 4]}]},
    }
    row.update(overrides)
    return row


def test_valid_row():
    assert validate_row(_row()) == []


@pytest.mark.parametrize("overrides, fragment", [
    ({"query": " "}, "query is required"),
    ({"category": "other"}, "category must be"),
    ({"expected_regions": ["SG"]}, "expected_regions must be"),
    ({"expected_layout": "unified"}, "'single' goes with exactly one"),
    ({"expected_pages": {"AU": [{"title": "Guide", "pages": []}]}}, "list of page numbers"),
    ({"expected_pages": {}}, "reviewed rows need expected_pages for AU"),
    ({"history": [{"role": "system", "content": "x"}]}, "history entries"),
])
def test_invalid_rows(overrides, fragment):
    assert any(fragment in error for error in validate_row(_row(**overrides)))


def test_unreviewed_row_may_lack_pages():
    assert validate_row(_row(expected_pages={}, needs_review=True)) == []


def test_load_golden_reports_duplicates_and_bad_json(tmp_path):
    path = tmp_path / "golden.jsonl"
    path.write_text(f"{json.dumps(_row())}\n{json.dumps(_row())}\nnot json\n", encoding="utf-8")
    with pytest.raises(ValueError) as error:
        load_golden(str(path))
    assert "duplicate id" in str(error.value) and "line 3" in str(error.value)


def test_shipped_golden_set_is_valid():
    rows = load_golden(str(run_eval.EVALS_DIR / "golden.jsonl"))
    assert rows


@pytest.mark.parametrize("answer", [
    "Malaysia:\nStep one\n\nAustralia:\nStep two",
    "### Malaysia\ntext\n### Australia\ntext",
    "**Malaysia:** use the portal\n**Australia**: use email",
    "- **Taiwan (台灣):**\n  text\n- **Vietnam (Việt Nam):**\n  text",
    "馬來西亞：\n內容\n澳洲：\n內容",
])
def test_region_headers_mean_per_region(answer):
    assert len(metrics.header_regions(answer)) == 2
    assert metrics.classify_layout(answer, ["MY", "AU", "TW", "VN"]) == "per_region"


def test_region_mentioned_in_prose_is_not_a_header():
    answer = "Malaysia and Australia follow the same steps.\n1. Open the portal."
    assert metrics.header_regions(answer) == []
    assert metrics.classify_layout(answer, ["MY", "AU", "TW", "VN"]) == "unified"
    assert metrics.classify_layout(answer, ["AU"]) == "single"


def test_per_region_layout_must_cover_every_expected_region():
    all_four = ["MY", "AU", "TW", "VN"]
    full = "Malaysia:\na\nAustralia:\nb\nTaiwan:\nc\nVietnam:\nd"
    partial = "Taiwan:\nonly this region"
    pair = "Malaysia:\na\nVietnam:\nb"
    assert metrics.layout_matches(full, all_four, "per_region", all_four)
    assert not metrics.layout_matches(partial, all_four, "per_region", all_four)
    assert metrics.layout_matches(pair, all_four, "per_region", ["MY", "VN"])
    assert not metrics.layout_matches(pair, all_four, "unified", ["MY", "VN"])
    assert metrics.layout_matches("Open the portal.", all_four, "unified", all_four)
    assert metrics.layout_matches("Open the portal.", ["AU"], "single", ["AU"])


def test_routed_regions():
    assert metrics.routed_regions(None) == ["MY", "AU", "TW", "VN"]
    assert metrics.routed_regions(["VN", "GENERAL"]) == ["VN"]


def test_recall_precision_and_coverage():
    documents = {"d1": {"title": "MY guide", "checksum": "m"}, "d2": {"title": "AU guide", "checksum": None}}
    row = {"expected_pages": {
        "MY": [{"checksum": "m", "pages": [1, 2]}],
        "AU": [{"title": "AU guide", "pages": [5]}],
        "TW": [],
    }}
    expected, unresolved = metrics.expected_page_sets(row, documents)
    retrieved = metrics.retrieved_page_set([{"document_id": "d1", "pages": [1, 7]}])
    score = metrics.score_retrieval(expected, retrieved)

    assert unresolved == []
    assert score["recall_by_region"] == {"MY": 0.5, "AU": 0.0}
    assert score["recall"] == round(1 / 3, 4)
    assert score["precision"] == 0.5
    assert score["region_coverage"] == 0.5
    assert metrics.citation_precision([{"document_id": "d1", "page_number": 1}], expected) == 1.0


def test_unresolved_reference_and_empty_expectation():
    _, unresolved = metrics.expected_page_sets({"expected_pages": {"MY": [{"checksum": "zz", "pages": [1]}]}}, {})
    assert unresolved == ["zz"]
    assert metrics.score_retrieval({}, set())["recall"] is None


def test_percentile_and_summary_skip_invalid_rows():
    assert metrics.percentile([10, 20, 30, 40], 50) == 20
    assert metrics.percentile([10, 20, 30, 40], 95) == 40
    assert metrics.percentile([], 50) is None
    summary = metrics.summarize([
        {"category": "single_region", "recall": 1.0, "ttft_ms": 100, "stage_ms": {"search": 5}},
        {"category": "single_region", "recall": 0.0, "invalid": "embedding call failed"},
    ])
    assert (summary["questions"], summary["scored"], summary["invalid"]) == (2, 1, 1)
    assert summary["recall"] == 1.0
    assert summary["stage_ms"]["search"]["p50"] == 5


@pytest.fixture
def harness(tmp_path):
    """The real pipeline with its database, embedding and Gemini calls mocked."""
    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=AsyncMock())
    session_cm.__aexit__ = AsyncMock(return_value=None)
    golden = tmp_path / "golden.jsonl"
    golden.write_text(json.dumps(_row()) + "\n", encoding="utf-8")
    hit = {"document_id": "d1", "title": "Guide", "page_number": 3, "context_pages": [3, 4],
           "region": "AU", "combined_score": 0.9, "parent_content": "text", "file_url": ""}
    orch = "app.services.rag.orchestrator"
    with patch(f"{orch}.get_session_factory", return_value=MagicMock(return_value=session_cm)), \
         patch("app.services.embeddings.embed_text", return_value=[0.1] * 1536), \
         patch(f"{orch}.hybrid_search", new_callable=AsyncMock, return_value=[hit]), \
         patch(f"{orch}._iter_gemini_stream", side_effect=lambda m: _aiter(
             [("Register online [1]", None), ("", {"prompt_tokens": 10, "completion_tokens": 5})])), \
         patch("app.repositories.cache.CacheRepository.find_cached", new_callable=AsyncMock) as find, \
         patch("app.repositories.chat.ChatLogRepository.add", new_callable=AsyncMock) as log, \
         patch.object(run_eval, "load_documents", new_callable=AsyncMock,
                      return_value={"d1": {"title": "Guide", "checksum": "abc"}}), \
         patch.object(run_eval, "close_engine", new_callable=AsyncMock), \
         patch("app.config.settings.gemini_api_key", "g-test"):
        yield {"golden": str(golden), "out": tmp_path / "out.json", "find": find, "log": log}


@pytest.mark.parametrize("mode", ["retrieval", "full"])
def test_harness_run(harness, mode):
    code = run_eval.main(["--golden", harness["golden"], "--mode", mode, "--out", str(harness["out"])])
    report = json.loads(harness["out"].read_text(encoding="utf-8"))
    row = report["rows"][0]

    assert code == 0
    assert "invalid" not in row
    assert row["recall"] == 1.0 and row["routing_correct"] is True
    assert report["summary"]["scored"] == 1
    if mode == "full":
        assert row["layout"] == "single" and row["layout_correct"] is True
        assert row["citation_precision"] == 1.0
        assert row["ttft_ms"] is not None
    harness["find"].assert_not_awaited()
    harness["log"].assert_not_awaited()


def test_export_candidates_prefers_thumbs_down():
    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=AsyncMock())
    session_cm.__aexit__ = AsyncMock(return_value=None)
    down = [{"query": "Reset password", "source": "thumbs_down", "note": "wrong"}]
    frequent = [{"query": "reset password", "source": "chat_logs", "note": ""},
                {"query": "Submit quote", "source": "chat_logs", "note": ""}]
    with patch.object(export_candidates, "get_session_factory", return_value=MagicMock(return_value=session_cm)), \
         patch.object(export_candidates, "close_engine", new_callable=AsyncMock), \
         patch.object(export_candidates, "_thumbs_down", new_callable=AsyncMock, return_value=down), \
         patch.object(export_candidates, "_frequent", new_callable=AsyncMock, return_value=frequent):
        import asyncio
        rows = asyncio.run(export_candidates.export(10))

    assert [(r["query"], r["source"]) for r in rows] == [("Reset password", "thumbs_down"), ("Submit quote", "chat_logs")]
    assert all(validate_row(r) == [] for r in rows)


def _result(*hits, target=None, invalid=None):
    row = {"id": "q1", "target_regions": target,
           "retrieved": [{"document_id": d, "pages": p, "region": "AU"} for d, p in hits]}
    if invalid:
        row["invalid"] = invalid
    return {"rows": [row]}


def test_compare_flags_any_change_in_retrieval_or_routing():
    from evals.compare import differences
    base = _result(("d1", [1, 2]))
    assert differences(base, _result(("d1", [1, 2]))) == []
    assert differences(base, _result(("d1", [1, 2, 3]))) == ["q1: retrieved pages differ"]
    assert differences(base, _result(("d1", [1, 2]), target=["AU"])) == ["q1: routing None -> ['AU']"]
    assert "invalid row" in differences(base, _result(invalid="embedding call failed"))[0]
    assert differences(base, {"rows": []}) == ["q1: missing from new run"]


def _scored(*hits):
    return {"rows": [{"id": "q1", "target_regions": None,
                      "retrieved": [{"document_id": d, "pages": [1], "region": "AU", "score": sc} for d, sc in hits]}]}


def test_compare_ignores_a_swap_of_nearly_tied_results_only():
    from evals.compare import differences
    base = _scored(("d1", 0.4322), ("d2", 0.4312))
    assert differences(base, _scored(("d2", 0.4344), ("d1", 0.4331))) == []
    far = _scored(("d1", 0.50), ("d2", 0.40))
    assert differences(far, _scored(("d2", 0.40), ("d1", 0.50))) == ["q1: retrieved pages differ"]
    assert differences(base, _scored(("d1", 0.4322), ("d3", 0.4312))) == ["q1: retrieved pages differ"]
