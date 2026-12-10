"""Document ingestion orchestrator for Hybrid Page RAG.

Flow: hash -> (skip if exists) -> parse -> chunk pages -> embed and enrich -> upload -> write document and pages.
Runs blocking HTTP/CPU work in threads so it can be awaited from async routes.
"""

import asyncio
import hashlib
import logging
from typing import List, Optional, Sequence
from uuid import UUID

from app.config import settings
from app.db.session import get_session_factory
from app.models.tables import DocumentPage
from app.repositories.documents import DocumentRepository, PageRepository
from app.services import chunker, embeddings, page_enrichment, parser, source_pages, storage
from app.services.pricing import cost_usd

logger = logging.getLogger(__name__)


class IngestResult:
    def __init__(self, document_id: Optional[UUID], title: str, status: str,
                 page_count: int = 0, cost_usd: float = 0.0, message: str = ""):
        self.document_id = document_id
        self.title = title
        self.status = status # "created" | "skipped" | "failed"
        self.page_count = page_count
        self.cost_usd = cost_usd
        self.message = message

    @property
    def parent_count(self) -> int:
        """Backward compatibility for legacy serializers."""
        return self.page_count

    @property
    def child_count(self) -> int:
        """Backward compatibility for legacy serializers."""
        return self.page_count

    def to_dict(self) -> dict:
        return {
            "document_id": str(self.document_id) if self.document_id else None,
            "title": self.title,
            "status": self.status,
            "page_count": self.page_count,
            "parent_count": self.page_count,
            "child_count": self.page_count,
            "cost_usd": round(self.cost_usd, 6),
            "message": self.message,
        }


def _compute_hash(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


async def _ingest_blocking(
    file_bytes: bytes,
    title: str,
    filename: str,
    content_type: str,
    overwrite: bool = True,
    regions: Optional[Sequence[str]] = None,
    view_pdf: Optional[bytes] = None,
) -> IngestResult:
    file_hash = _compute_hash(file_bytes)

    factory = get_session_factory()
    async with factory() as session:
        doc_repo = DocumentRepository(session)
        page_repo = PageRepository(session)

        # Check existing by hash or title
        existing = await doc_repo.get_by_hash(file_hash)
        if not existing:
            existing = await doc_repo.get_by_title(title)

        if existing and not overwrite:
            return IngestResult(
                document_id=existing.id, title=title, status="skipped",
                message="File already ingested.",
            )

        is_markdown = (
            (content_type and content_type.lower() in ("text/markdown", "text/x-markdown", "text/plain")) or
            filename.lower().endswith((".md", ".markdown", ".txt"))
        )

        if is_markdown:
            raw_text = file_bytes.decode("utf-8", errors="replace")
            page_chunks = await asyncio.to_thread(chunker.chunk_markdown_document, raw_text)
            in_t, out_t, parse_cost = 0, 0, 0.0
            if not page_chunks:
                return IngestResult(None, title, "failed", message="Markdown parsing produced no content.")
        else:
            # Parse PDF (blocking HTTP/CPU → thread)
            try:
                pages, in_t, out_t, parse_cost = await asyncio.to_thread(
                    parser.parse_pdf_to_markdown, file_bytes,
                )
            except parser.OCRError as e:
                return IngestResult(None, title, "failed", message=str(e))
            if not pages:
                return IngestResult(None, title, "failed", message="No parseable text found.")

            # Chunk into page objects (pure CPU → thread)
            page_chunks = await asyncio.to_thread(chunker.chunk_pages, pages)
            if not page_chunks:
                return IngestResult(None, title, "failed", message="Page chunking produced no content.")

        # A PDF to view beside the markdown: find each chunk's page before any model call.
        pdf_pages = [None] * len(page_chunks)
        if view_pdf is not None:
            if not is_markdown:
                return IngestResult(None, title, "failed", message="A viewing PDF only applies to a markdown upload.")
            try:
                texts = await asyncio.to_thread(source_pages.pdf_page_texts, view_pdf)
                pdf_pages = source_pages.locate_source_pages([p["content"] for p in page_chunks], texts)
            except Exception as e:
                return IngestResult(None, title, "failed", message=str(e))

        # Embed full page texts (blocking HTTP → thread)
        page_texts = [p["content"] for p in page_chunks]
        try:
            page_embeddings = await asyncio.to_thread(embeddings.embed_texts, page_texts)
        except embeddings.EmbeddingError as e:
            return IngestResult(None, title, "failed", message=str(e))
        if len(page_embeddings) != len(page_texts):
            return IngestResult(None, title, "failed", message="Embedding count mismatch.")

        # Section map, summaries, search text and v2 embeddings. All model calls finish before the first write.
        group_name = await doc_repo.group_name(existing.doc_group_id) if existing else None
        try:
            sections = {
                p["page_number"]: f for p, f in zip(page_chunks, page_enrichment.section_fields(page_texts))
            }
            enriched = await asyncio.to_thread(
                page_enrichment.enrich_pages, title, group_name, page_chunks, sections,
            )
        except Exception as e:
            logger.error(f"Page enrichment failed for '{title}': {e}")
            return IngestResult(None, title, "failed", message=f"Page enrichment failed: {e}")
        parse_cost = float(parse_cost) + sum(f.cost_usd for f in enriched.values())

        # Upload only once the pages are ready, so a failed ingest leaves no stored file behind.
        stored = (file_bytes, filename, content_type)
        if view_pdf is not None:
            stored = (view_pdf, f"{filename.rsplit('.', 1)[0]}.pdf", "application/pdf")
        file_url, object_id = await storage.store_and_record(stored[0], "manuals", stored[1], stored[2])
        if not file_url:
            return IngestResult(None, title, "failed", message="Upload failed.")

        language = page_enrichment.detect_language(" ".join(page_texts[:3]))
        if existing and overwrite:
            # Keep the regions, group and type the document already has unless the request sets regions.
            existing.object_id = object_id
            existing.input_tokens = in_t
            existing.output_tokens = out_t
            existing.cost_usd = round(float(parse_cost), 6)
            existing.status = "active"
            existing.language = existing.language or language
            if regions:
                existing.regions = list(regions)
                existing.region = page_enrichment.legacy_region(regions)
            elif not existing.regions:
                existing.regions = page_enrichment.suggest_regions(existing.title)
                existing.region = page_enrichment.legacy_region(existing.regions)
            doc = existing
            status = "updated"
        else:
            doc = await doc_repo.create(
                title=title,
                object_id=object_id,
                input_tokens=in_t,
                output_tokens=out_t,
                cost_usd=parse_cost,
                regions=list(regions) if regions else page_enrichment.suggest_regions(title),
                language=language,
                doc_type="faq" if "faq" in title.lower() else "guide",
                commit=False,
            )
            status = "created"

        # One commit for the document row and all of its pages.
        await page_repo.replace_pages(doc.id, [
            {
                "page_number": p_chunk["page_number"], "content": p_chunk["content"], "embedding": p_emb,
                "source_page": source_page,
                **_enrichment_columns(enriched[p_chunk["page_number"]]),
            }
            for p_chunk, p_emb, source_page in zip(page_chunks, page_embeddings, pdf_pages)
        ])

        counts = await page_repo.count_by_document(doc.id)
        return IngestResult(
            document_id=doc.id, title=title, status=status,
            page_count=counts["page_count"],
            cost_usd=parse_cost,
            message=f"Document {status} with {counts['page_count']} page(s).",
        )


def _enrichment_columns(fields: "page_enrichment.PageFields") -> dict:
    return {
        "section_id": fields.section_id, "section_title": fields.section_title, "continues_prev": fields.continues_prev,
        "summary_en": fields.summary_en, "keywords_en": fields.keywords_en, "search_text": fields.search_text,
        "embedding_v2": fields.embedding_v2, "enriched_at": fields.enriched_at,
    }


async def ingest_document(
    file_bytes: bytes,
    title: str,
    filename: str,
    content_type: str,
    overwrite: bool = True,
    regions: Optional[Sequence[str]] = None,
    view_pdf: Optional[bytes] = None,
) -> IngestResult:
    return await _ingest_blocking(
        file_bytes, title, filename, content_type, overwrite=overwrite, regions=regions, view_pdf=view_pdf,
    )


async def bulk_ingest_documents(
    items: List[dict],
    overwrite: bool = True,
    regions: Optional[Sequence[str]] = None,
) -> List[IngestResult]:
    results = []
    for item in items:
        res = await _ingest_blocking(
            file_bytes=item["file_bytes"],
            title=item.get("title") or item["filename"],
            filename=item["filename"],
            content_type=item.get("content_type", "application/pdf"),
            overwrite=overwrite,
            regions=regions,
        )
        results.append(res)
    return results


async def test_ingest_document(
    file_bytes: bytes,
    filename: str,
    title: Optional[str] = None,
    mode: str = "single",
    page_number: int = 1,
) -> dict:
    """Run Vision OCR on a document or specific page WITHOUT saving to database."""
    import fitz
    from google import genai
    from google.genai import types

    doc_title = title or filename
    doc = fitz.open(stream=file_bytes, filetype="pdf")
    total_pages = len(doc)
    doc.close()

    if mode == "single":
        target_pages = [max(1, min(page_number, total_pages))]
    else:
        target_pages = list(range(1, min(total_pages, parser.MAX_PAGES) + 1))

    def _parse_pages():
        d = fitz.open(stream=file_bytes, filetype="pdf")
        client = genai.Client(api_key=settings.gemini_api_key)
        prompt = parser.VISION_OCR_PROMPT
        tasks = []
        for p_num in target_pages:
            p_idx = p_num - 1
            if 0 <= p_idx < len(d):
                page = d[p_idx]
                pix = page.get_pixmap(dpi=150)
                png_bytes = pix.tobytes("png")
                raw_text = page.get_text().strip()
                tasks.append((p_num, png_bytes, raw_text))
        d.close()

        results = []
        total_in = 0
        total_out = 0
        for p_num, png_bytes, raw_txt in tasks:
            error = None
            try:
                _, text, in_tok, out_tok = parser._parse_single_page_vision(
                    client, settings.gemini_chat_model, prompt, png_bytes, p_num, raw_txt, types
                )
            except parser.OCRError as e:
                text, in_tok, out_tok, error = "", 0, 0, str(e)
            total_in += in_tok
            total_out += out_tok
            cost = cost_usd(settings.gemini_chat_model, in_tok, out_tok)
            results.append({
                "page_number": p_num,
                "markdown": text,
                "error": error,
                "in_tokens": in_tok,
                "out_tokens": out_tok,
                "cost_usd": round(cost, 6),
            })
        total_cost = cost_usd(settings.gemini_chat_model, total_in, total_out)
        return results, total_in, total_out, round(total_cost, 6)

    parsed_results, total_in, total_out, total_cost = await asyncio.to_thread(_parse_pages)

    factory = get_session_factory()
    async with factory() as session:
        doc_repo = DocumentRepository(session)
        page_repo = PageRepository(session)
        file_hash = _compute_hash(file_bytes)
        existing_doc = await doc_repo.get_by_hash(file_hash)
        if not existing_doc:
            all_docs = await doc_repo.list_all(limit=500)
            existing_doc = next((d for d in all_docs if d.title == doc_title), None)

        for res in parsed_results:
            p_num = res["page_number"]
            res["exists_in_db"] = False
            res["db_content_preview"] = None
            if existing_doc:
                existing_page = await page_repo.get_page_by_num(existing_doc.id, p_num)
                if existing_page:
                    res["exists_in_db"] = True
                    res["db_content_preview"] = (existing_page.content or "")[:200]

    return {
        "filename": filename,
        "title": doc_title,
        "total_pdf_pages": total_pages,
        "mode": mode,
        "results": parsed_results,
        "total_in_tokens": total_in,
        "total_out_tokens": total_out,
        "total_cost_usd": total_cost,
    }


async def commit_ingest_pages(
    filename: str,
    title: str,
    pages: List[dict],
    file_bytes: Optional[bytes] = None,
    regions: Optional[Sequence[str]] = None,
) -> dict:
    """Commit/overwrite specific tested pages into PostgreSQL with gemini-embedding-2 vectors.

    The section map is rebuilt from all of the document's pages (stored ones plus these), and only
    the committed pages are re-summarised and re-embedded for v2; sections of the other pages are
    refreshed too, since an edited heading can move a section boundary.
    """
    factory = get_session_factory()
    async with factory() as session:
        doc_repo = DocumentRepository(session)
        page_repo = PageRepository(session)

        doc = None
        if file_bytes:
            file_hash = _compute_hash(file_bytes)
            doc = await doc_repo.get_by_hash(file_hash)
        if not doc:
            all_docs = await doc_repo.list_all(limit=500)
            doc = next((d for d in all_docs if d.title == title or d.title == filename), None)

        incoming = {int(p["page_number"]): p["markdown"] for p in pages}
        empty = sorted(n for n, markdown in incoming.items() if not (markdown or "").strip())
        if empty:
            raise RuntimeError(f"Page(s) {', '.join(map(str, empty))} have no text; nothing was committed.")
        stored = {pg.page_number: pg for pg in await page_repo.list_pages(doc.id)} if doc else {}
        contents = {n: pg.content for n, pg in stored.items()}
        contents.update(incoming)
        numbers = sorted(contents)
        sections = dict(zip(numbers, page_enrichment.section_fields([contents[n] for n in numbers])))

        group_name = await doc_repo.group_name(doc.doc_group_id) if doc else None
        changed = [{"page_number": n, "content": incoming[n]} for n in sorted(incoming)]
        try:
            enriched = await asyncio.to_thread(
                page_enrichment.enrich_pages, doc.title if doc else (title or filename), group_name, changed, sections,
            )
            page_numbers = sorted(incoming)
            vectors = await asyncio.to_thread(embeddings.embed_texts, [incoming[n] for n in page_numbers])
            v1_vectors = dict(zip(page_numbers, vectors))
        except Exception as e:
            raise RuntimeError(f"Page enrichment failed, nothing was committed: {e}")

        if not doc:
            object_id = None
            if file_bytes:
                _, object_id = await storage.store_and_record(file_bytes, "manuals", filename, "application/pdf")
            doc_title = title or filename
            doc = await doc_repo.create(
                title=doc_title, object_id=object_id,
                regions=list(regions) if regions else page_enrichment.suggest_regions(doc_title),
                language=page_enrichment.detect_language(" ".join(incoming[n] for n in sorted(incoming)[:3])),
                doc_type="faq" if "faq" in doc_title.lower() else "guide", commit=False,
            )
        elif regions:
            doc.regions = list(regions)
            doc.region = page_enrichment.legacy_region(regions)
        elif not doc.regions:
            doc.regions = page_enrichment.suggest_regions(doc.title)
            doc.region = page_enrichment.legacy_region(doc.regions)

        doc.cost_usd = round(float(doc.cost_usd or 0) + sum(f.cost_usd for f in enriched.values()), 6)

        # One commit: new and changed pages, and the refreshed sections of the untouched ones.
        for n, page in stored.items():
            if n not in incoming:
                page.section_id, page.section_title, page.continues_prev = (
                    sections[n].section_id, sections[n].section_title, sections[n].continues_prev,
                )
        for n in sorted(incoming):
            columns = {"content": incoming[n], "embedding": v1_vectors[n], **_enrichment_columns(enriched[n])}
            if n in stored:
                for key, value in columns.items():
                    setattr(stored[n], key, value)
            else:
                session.add(DocumentPage(document_id=doc.id, page_number=n, **columns))
        await session.commit()

        return {
            "status": "committed",
            "document_id": str(doc.id),
            "document_title": doc.title,
            "committed_pages": sorted(incoming),
            "message": f"Successfully committed {len(incoming)} page(s) to database (Document ID: {doc.id}).",
        }
