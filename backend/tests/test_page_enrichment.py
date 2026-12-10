import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import embeddings, ingest, page_enrichment as pe


# ── document-level rules ────────────────────────────────────────────────────

def test_regions_are_normalised_in_fixed_order_and_general_means_all():
    assert pe.normalize_regions(["vn", "MY"]) == ["MY", "VN"]
    assert pe.normalize_regions(["GENERAL"]) == ["MY", "AU", "TW", "VN"]


@pytest.mark.parametrize("bad", [[], [""], ["XX"], ["MY", "UK"]])
def test_bad_or_missing_regions_are_rejected(bad):
    with pytest.raises(ValueError):
        pe.normalize_regions(bad)


def test_suggested_regions_use_word_matches_and_default_to_all_four():
    assert pe.suggest_regions("1.0 Supplier Registration Guide (Australia)") == ["AU"]
    assert pe.suggest_regions("Auction setup and update my profile") == ["MY", "AU", "TW", "VN"]
    assert pe.suggest_regions("Contacts for Malaysia and Vietnam") == ["MY", "VN"]


def test_the_old_region_column_is_the_code_for_one_region_and_general_otherwise():
    assert pe.legacy_region(["TW"]) == "TW"
    assert pe.legacy_region(["MY", "AU"]) == "GENERAL"
    assert pe.legacy_region(["MY", "AU", "TW", "VN"]) == "GENERAL"


def test_language_codes_are_the_stored_ones():
    assert pe.detect_language("How do I register") == "en"
    assert pe.detect_language("如何註冊供應商") == "zh-Hant"
    assert pe.detect_language("Làm thế nào để đăng ký") == "vi"


# ── page-level text ─────────────────────────────────────────────────────────

def test_search_text_is_content_summary_then_keywords():
    assert pe.build_search_text("# Title\nbody", "A summary.", ["a b", "c"]) == "# Title\nbody\nA summary.\na b c"


def test_embedding_text_matches_the_format_used_for_the_existing_pages():
    text = pe.embedding_text("Group", "Doc", "Section A", "Summary.", "x" * 30000)
    head = "Group | Doc | section: Section A\nSummary.\n\n"
    assert text.startswith(head) and len(text) == len(head) + 20000
    assert pe.embedding_text("Doc", "Doc", None, "S", "c") == "Doc | Doc\nS\n\nc"


# ── enrichment ──────────────────────────────────────────────────────────────

PAGES = [{"page_number": 1, "content": "# Intro\nhello"}, {"page_number": 2, "content": "# Intro (Cont.)\nmore"}]


def sections_for(pages):
    return dict(zip([p["page_number"] for p in pages], pe.section_fields([p["content"] for p in pages])))


def test_enrich_pages_fills_every_field_with_the_task_type_embedding():
    seen = {}

    def fake_embed(texts):
        seen["texts"] = texts
        return [[0.1] * 3 for _ in texts]

    with patch.object(pe, "summarise_pages", return_value={1: ("S1.", ["k1"]), 2: ("S2.", ["k2", "k3"])}), \
            patch.object(pe.embeddings, "embed_documents", side_effect=fake_embed):
        out = pe.enrich_pages("Doc", None, PAGES, sections_for(PAGES))
    assert out[2].continues_prev is True and out[1].section_id == out[2].section_id
    assert out[2].search_text == "# Intro (Cont.)\nmore\nS2.\nk2 k3" and out[1].enriched_at is not None
    assert seen["texts"][0] == "Doc | Doc | section: Intro\nS1.\n\n# Intro\nhello"


def test_a_failed_embedding_or_summary_raises_so_nothing_is_stored():
    with patch.object(pe, "summarise_pages", side_effect=pe.EnrichmentError("boom")):
        with pytest.raises(pe.EnrichmentError):
            pe.enrich_pages("Doc", None, PAGES, sections_for(PAGES))
    with patch.object(pe, "summarise_pages", return_value={1: ("S", ["k"]), 2: ("S", ["k"])}), \
            patch.object(pe.embeddings, "embed_documents", side_effect=RuntimeError("HTTP 500")):
        with pytest.raises(RuntimeError):
            pe.enrich_pages("Doc", None, PAGES, sections_for(PAGES))


def test_embed_documents_has_no_pseudo_vector_fallback():
    response = MagicMock(status_code=400)
    with patch.object(embeddings.settings, "gemini_api_key", "test"), patch.object(embeddings._session, "post", return_value=response):
        with pytest.raises(RuntimeError):
            embeddings.embed_documents(["a"])
    with patch.object(embeddings.settings, "gemini_api_key", ""):
        with pytest.raises(RuntimeError):
            embeddings.embed_documents(["a"])


def test_embed_documents_sends_the_document_task_type():
    dim = embeddings.settings.gemini_embedding_dim
    response = MagicMock(status_code=200)
    response.json.return_value = {"embeddings": [{"values": [0.0] * dim}]}
    key = patch.object(embeddings.settings, "gemini_api_key", "test")
    with key, patch.object(embeddings._session, "post", return_value=response) as post:
        assert len(embeddings.embed_documents(["a"])[0]) == dim
    assert post.call_args.kwargs["json"]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"
    assert "key=" not in post.call_args.args[0] and post.call_args.kwargs["headers"] == {"x-goog-api-key": "test"}


def test_a_connection_error_never_puts_the_request_url_or_key_in_the_message():
    error = embeddings.requests.ConnectionError("Max retries exceeded with url: /v1beta/models/m:batchEmbedContents?key=SECRET")
    with patch.object(embeddings.settings, "gemini_api_key", "SECRET"), patch.object(embeddings.time, "sleep"), \
            patch.object(embeddings._session, "post", side_effect=error):
        with pytest.raises(RuntimeError) as caught:
            embeddings.embed_documents(["a"])
    assert "SECRET" not in str(caught.value) and "ConnectionError" in str(caught.value)


# ── ingest ──────────────────────────────────────────────────────────────────

def _ingest(enrich_side_effect, regions=None, existing=None):
    repo = MagicMock()
    repo.get_by_hash = AsyncMock(return_value=existing)
    repo.get_by_title = AsyncMock(return_value=None)
    repo.group_name = AsyncMock(return_value=None)
    repo.create = AsyncMock(return_value=MagicMock(id="doc-1"))
    pages = MagicMock()
    pages.replace_pages = AsyncMock()
    pages.count_by_document = AsyncMock(return_value={"page_count": 2})
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=MagicMock())
    factory.return_value.__aexit__ = AsyncMock(return_value=None)
    markdown = b"# Intro\nhello\n\n# Next\nworld"
    with patch.object(ingest, "get_session_factory", return_value=factory), \
            patch.object(ingest, "DocumentRepository", return_value=repo), patch.object(ingest, "PageRepository", return_value=pages), \
            patch.object(ingest.storage, "store_and_record", AsyncMock(return_value=("url", "obj"))) as store, \
            patch.object(ingest.embeddings, "embed_texts", side_effect=lambda t: [[0.0] * 3 for _ in t]), \
            patch.object(ingest.page_enrichment, "enrich_pages", side_effect=enrich_side_effect):
        result = asyncio.run(ingest.ingest_document(markdown, "Guide (Taiwan)", "g.md", "text/markdown", regions=regions))
    repo.stored = store.await_count
    return result, repo, pages


def test_an_enrichment_failure_fails_the_ingest_and_writes_nothing():
    result, repo, pages = _ingest(pe.EnrichmentError("boom"))
    assert result.status == "failed" and "enrichment" in result.message.lower()
    repo.create.assert_not_called()
    pages.replace_pages.assert_not_called()
    assert repo.stored == 0  # nothing uploaded either


def test_a_new_document_gets_regions_language_and_enriched_pages_in_one_write():
    def enrich(title, group, chunks, sections):
        return {c["page_number"]: pe.PageFields(c["page_number"], sections[c["page_number"]].section_id, None, False,
                                                "S", ["k"], "text", [0.0] * 3, None) for c in chunks}

    result, repo, pages = _ingest(enrich)
    assert result.status == "created"
    kwargs = repo.create.call_args.kwargs
    assert kwargs["regions"] == ["TW"] and kwargs["language"] == "en" and kwargs["commit"] is False
    rows = pages.replace_pages.call_args.args[1]
    assert len(rows) >= 1 and all(r["summary_en"] == "S" and r["embedding_v2"] == [0.0] * 3 for r in rows)


def test_an_explicit_region_choice_wins_over_the_title():
    def enrich(title, group, chunks, sections):
        return {c["page_number"]: pe.PageFields(c["page_number"], 1, None, False, "S", ["k"], "t", [0.0], None) for c in chunks}

    _, repo, _ = _ingest(enrich, regions=["MY", "VN"])
    assert repo.create.call_args.kwargs["regions"] == ["MY", "VN"]


def test_overwriting_keeps_the_existing_regions_unless_new_ones_are_given():
    def enrich(title, group, chunks, sections):
        return {c["page_number"]: pe.PageFields(c["page_number"], 1, None, False, "S", ["k"], "t", [0.0], None) for c in chunks}

    existing = MagicMock(id="doc-1", title="Guide", regions=["MY", "AU"], region="GENERAL", language="en", doc_group_id=None)
    _ingest(enrich, existing=existing)
    assert existing.regions == ["MY", "AU"] and existing.status == "active"
    _ingest(enrich, regions=["VN"], existing=existing)
    assert existing.regions == ["VN"] and existing.region == "VN"


# ── playground commit ───────────────────────────────────────────────────────

def _commit(enrich_side_effect):
    untouched = MagicMock(page_number=2, content="# Intro (Cont.)\nmore", section_id=None, summary_en="old")
    changed = MagicMock(page_number=1, content="# Old\ntext")
    doc = MagicMock(id="doc-1", title="Guide", regions=["MY"], region="MY", doc_group_id=None)
    repo = MagicMock()
    repo.list_all = AsyncMock(return_value=[doc])
    repo.group_name = AsyncMock(return_value=None)
    pages = MagicMock()
    pages.list_pages = AsyncMock(return_value=[changed, untouched])
    session = MagicMock()
    session.commit = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=None)
    doc.title = "Guide"
    with patch.object(ingest, "get_session_factory", return_value=factory), \
            patch.object(ingest, "DocumentRepository", return_value=repo), patch.object(ingest, "PageRepository", return_value=pages), \
            patch.object(ingest.embeddings, "embed_texts", side_effect=lambda t: [[0.0] for _ in t]), \
            patch.object(ingest.page_enrichment, "enrich_pages", side_effect=enrich_side_effect) as enrich:
        error = None
        try:
            asyncio.run(ingest.commit_ingest_pages("g.pdf", "Guide", [{"page_number": 1, "markdown": "# Intro\nnew"}]))
        except RuntimeError as e:
            error = e
    return error, session, enrich, changed, untouched


def test_commit_enriches_only_changed_pages_and_refreshes_the_sections_of_the_rest():
    def enrich(title, group, chunks, sections):
        return {c["page_number"]: pe.PageFields(c["page_number"], sections[c["page_number"]].section_id, "Intro", False,
                                                "new", ["k"], "t", [0.0], None) for c in chunks}

    error, session, mock, changed, untouched = _commit(enrich)
    assert error is None
    assert [c["page_number"] for c in mock.call_args.args[2]] == [1]
    assert changed.content == "# Intro\nnew" and changed.summary_en == "new"
    assert untouched.summary_en == "old" and untouched.section_id == 1 and untouched.continues_prev is True
    session.commit.assert_awaited_once()


def test_a_failed_commit_enrichment_changes_and_commits_nothing():
    error, session, _, changed, untouched = _commit(pe.EnrichmentError("boom"))
    assert error is not None and changed.content == "# Old\ntext" and untouched.section_id is None
    session.commit.assert_not_awaited()
