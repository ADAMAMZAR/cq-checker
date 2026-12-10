import asyncio

from app.services.rag import layout as lay
from app.services.rag import orchestrator, prompt_v2
from app.services.rag.scope import resolve_scope

ALL = ("MY", "AU", "TW", "VN")


def results(*applies):
    return [{"title": f"Doc {i}", "page_number": i, "page_number_start": i, "page_number_end": i,
             "parent_content": f"text {i}", "applies_to": list(a), "region": a[0]} for i, a in enumerate(applies, 1)]


def decision(res, targets=ALL):
    return lay.decide_layout(res, list(targets))


def test_unified_prompt_forbids_headings_and_markers():
    d = decision(results(ALL))
    text = prompt_v2.build_system_prompt(d, resolve_scope("how do I register"))
    assert "ONE answer" in text and "@@REGION" not in text and "@@LAYOUT" not in text


def test_model_decided_prompt_defines_same_and_asks_for_the_verdict_line():
    d = decision(results(ALL, ("AU",)))
    text = prompt_v2.build_system_prompt(d, resolve_scope("how do I register"))
    assert "@@LAYOUT UNIFIED" in text and "@@LAYOUT PER_REGION" in text and "if unsure, choose PER_REGION" in text
    assert text.count("@@REGION ") == 4


def test_forced_per_region_prompt_lists_only_evidenced_regions_and_names_the_server_written_ones():
    d = decision(results(("MY",), ("AU",), ("VN",)))
    text = prompt_v2.build_system_prompt(d, resolve_scope("how do I register"))
    assert "@@REGION TW" not in text and "@@REGION MY" in text and "server writes the sections for Taiwan" in text


def test_business_rules_are_kept():
    text = prompt_v2.build_system_prompt(decision(results(("AU",)), ["AU"]), resolve_scope("in Australia?"))
    for phrase in ("https://supplier.ariba.com", "shall be implemented through", "G-011-General", "Business Partner Maintenance Form",
                   "I apologize, but my assistance is limited"):
        assert phrase in text
    assert "Deduplication" not in text


def test_evidence_labels_sources_with_regions_and_indexes_them():
    d = decision(results(ALL, ("AU",)))
    text = prompt_v2.build_evidence(results(ALL, ("AU",)), d)
    assert "applies to: MY, AU, TW, VN" in text and "AU: [1], [2]" in text and "MY: [1]" in text


def test_evidence_index_says_none_for_a_region_without_sources():
    res = results(("MY",), ("AU",))
    assert "TW: none" in prompt_v2.build_evidence(res, decision(res))


# ── streaming through the orchestrator ──────────────────────────────────────

def run_stream(monkeypatch, chunks, res, targets=ALL):
    d = decision(res, targets)
    trace = {"_v2": {"decision": d, "language": "en"}}

    async def fake_prepare(*a, **k):
        return None, res, [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}], []

    async def fake_finalize(*a, **k):
        return "msg-1"

    async def fake_stream(messages, max_tokens=None):
        for c in chunks:
            yield c, None
        yield "", {"prompt_tokens": 10, "completion_tokens": 5}

    monkeypatch.setattr(orchestrator, "_prepare", fake_prepare)
    monkeypatch.setattr(orchestrator, "_finalize", fake_finalize)
    monkeypatch.setattr(orchestrator, "_iter_gemini_stream", fake_stream)
    monkeypatch.setattr(orchestrator, "get_session_factory", lambda: None)

    async def collect():
        return [e async for e in orchestrator.answer_query_stream("q", trace=trace, retrieval="v2")]

    return asyncio.run(collect()), trace


def test_streamed_deltas_concatenate_to_the_stored_answer(monkeypatch):
    res = results(("MY", "AU"), ("TW",), ("VN",))
    events, trace = run_stream(monkeypatch, [
        "@@LAYOUT PER_REGION\n@@REGION MY\nMY step [1]\n@@RE", "GION AU\nAU step [1]\n@@REGION TW\nTW step [2]\n@@REGION VN\nVN step [3]",
    ], res)
    text = "".join(e["delta"] for e in events if "delta" in e)
    done = events[-1]
    assert [e["layout"] for e in events[:-1] if "layout" in e] == ["PER_REGION"]
    assert [e["section"] for e in events if "section" in e] == list(ALL)
    assert "@@" not in text and text.startswith("### Malaysia")
    assert done["layout"] == "PER_REGION" and done["collapsed"] is False
    assert trace["layout"] == "PER_REGION" and trace["ttft_ms"] >= 0


def test_a_region_with_no_documents_gets_a_server_written_section(monkeypatch):
    res = results(("MY",), ("AU",), ("VN",))
    events, trace = run_stream(monkeypatch, ["@@REGION MY\nm [1]\n@@REGION AU\na [2]\n@@REGION VN\nv [3]"], res)
    text = "".join(e["delta"] for e in events if "delta" in e)
    assert "### Taiwan (台灣)\n\nNo documentation found for Taiwan." in text
    assert trace["layout_violations"] is None


def test_identical_sections_collapse_and_the_done_answer_replaces_the_streamed_text(monkeypatch):
    res = results(("MY", "AU"), ("TW", "VN"))
    body = "1. Log in at supplier.ariba.com\n2. Click Account Settings\n3. Save the roles"
    events, trace = run_stream(monkeypatch, [
        "@@LAYOUT PER_REGION\n" + "".join(f"@@REGION {r}\n{body} [1]\n" for r in ALL)], res)
    done = events[-1]
    assert done["collapsed"] is True and "###" not in done["answer"] and trace["layout_collapsed"] is True
    assert any("###" in e.get("delta", "") for e in events)
