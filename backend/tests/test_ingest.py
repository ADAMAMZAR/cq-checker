"""Tests for the document ingestion orchestrator."""

import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.modules['google._upb._message'] = None
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from app.services import ingest
from app.services.ingest import ingest_document, _compute_hash, IngestResult


def test_compute_hash_stable():
    assert _compute_hash(b"abc") == _compute_hash(b"abc")
    assert _compute_hash(b"abc") != _compute_hash(b"abd")


def _run(existing=None, overwrite=True, pages=None, upload=("url", "obj")):
    """Ingest a PDF with the database, storage, parser and models replaced."""
    repo = MagicMock()
    repo.get_by_hash = AsyncMock(return_value=existing)
    repo.get_by_title = AsyncMock(return_value=None)
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=MagicMock())
    factory.return_value.__aexit__ = AsyncMock(return_value=None)
    with patch.object(ingest, "get_session_factory", return_value=factory), \
            patch.object(ingest, "DocumentRepository", return_value=repo), \
            patch.object(ingest.parser, "parse_pdf_to_markdown", return_value=(pages or [], 0, 0, 0.0)), \
            patch.object(ingest.embeddings, "embed_texts", side_effect=lambda t: [[0.0] for _ in t]), \
            patch.object(ingest.page_enrichment, "enrich_pages", return_value={}), \
            patch.object(ingest.storage, "store_and_record", AsyncMock(return_value=upload)):
        return asyncio.run(ingest_document(b"data", "Manual", "manual.pdf", "application/pdf", overwrite=overwrite))


def test_ingest_skips_an_existing_file_when_not_overwriting():
    existing = MagicMock(id="11111111-2222-3333-4444-555555555555")
    result = _run(existing=existing, overwrite=False)
    assert result.status == "skipped" and result.document_id == existing.id


def test_ingest_upload_failure_returns_failed():
    result = _run(pages=[{"page_number": 1, "text": "text"}], upload=(None, None))
    assert result.status == "failed" and "Upload" in result.message


def test_ingest_parse_failure_returns_failed():
    result = _run(pages=[])
    assert result.status == "failed" and "parseable" in result.message.lower()


def test_ingest_result_to_dict():
    r = IngestResult("abc", "T", "created", page_count=2, cost_usd=0.5)
    d = r.to_dict()
    assert d["document_id"] == "abc"
    assert d["page_count"] == 2
