"""TEMPORARY: attach original files to documents whose stored file is missing.

Used by the /link-files page. It only stores the file and points the document at it; pages,
summaries and embeddings are untouched. Because citations open page N of the file, a PDF is
checked against the stored pages first. Off in production. Delete this module, its router
line, the page and its tests once every document has its file.
"""

import asyncio
import os
import re
from urllib.parse import unquote
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from sqlalchemy import text

from app.config import settings
from app.db.session import get_session_factory
from app.models.tables import Document
from app.services import storage

router = APIRouter()

MAX_BYTES = 50 * 1024 * 1024  # the file route refuses to serve anything larger
CONTENT_TYPES = {".pdf": "application/pdf", ".md": "text/markdown", ".markdown": "text/markdown", ".txt": "text/plain"}
MIN_TEXT_MATCH = 0.35
LOCAL_PREFIX = "/api/files/local/"


def _local_only():
    if settings.environment.lower() == "production":
        raise HTTPException(status_code=404, detail="Not found.")


def _file_exists(file_url: str) -> bool:
    if not file_url or not file_url.startswith(LOCAL_PREFIX):
        return False
    return os.path.isfile(os.path.join(settings.upload_dir, unquote(file_url[len(LOCAL_PREFIX):])))


def _words(value: str) -> set:
    # Chinese has no spaces, so each character counts; other scripts count words of three letters or more.
    return set(re.findall(r"[\u4e00-\u9fff]|[^\W\u4e00-\u9fff]{3,}", (value or "").lower()))


def _check_pdf(data: bytes, stored: dict) -> str:
    """Why this PDF does not look like the document's source, or "" if it does."""
    import fitz

    try:
        pdf = fitz.open(stream=data, filetype="pdf")
    except Exception:
        raise HTTPException(status_code=400, detail="This file is not a readable PDF.")
    with pdf:
        expected = max(stored, default=0)
        if pdf.page_count != expected:
            return (f"The file has {pdf.page_count} pages but the document has {expected}, "
                    "so citations would open the wrong page.")
        scores = []
        for number, page in enumerate(pdf, 1):
            found = _words(page.get_text())
            if len(found) >= 15 and number in stored:  # picture-only pages cannot be compared
                scores.append(len(found & _words(stored[number])) / len(found))
    if scores and sum(scores) / len(scores) < MIN_TEXT_MATCH:
        share = round(100 * sum(scores) / len(scores))
        return f"The text does not match: only {share}% of the file's words appear on the same pages of this document."
    return ""


@router.get("/api/file-links", tags=["File Serving"])
async def list_file_links():
    _local_only()
    async with get_session_factory()() as session:
        rows = (await session.execute(text(
            "SELECT d.id, d.title, d.regions, f.name AS folder, o.file_url, "
            "(SELECT max(COALESCE(p.source_page, p.page_number)) FROM document_pages p WHERE p.document_id = d.id) AS pages "
            "FROM documents d LEFT JOIN object_storage o ON o.id = d.object_id "
            "LEFT JOIN document_folders f ON f.id = d.folder_id ORDER BY f.name, d.title"
        ))).mappings().all()
    return [
        {
            "id": str(r["id"]), "title": r["title"], "folder": r["folder"] or "", "regions": r["regions"] or [],
            "pages": r["pages"] or 0, "has_file": _file_exists(r["file_url"] or ""),
        }
        for r in rows
    ]


@router.post("/api/file-links/{document_id}", tags=["File Serving"])
async def link_file(document_id: UUID, file: UploadFile = File(...), force: bool = Form(False)):
    _local_only()
    stem, extension = os.path.splitext(file.filename or "")
    extension = extension.lower()
    if extension not in CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="Upload a PDF, Markdown or text file.")
    data = await file.read()
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="The file is empty or larger than 50 MB.")

    async with get_session_factory()() as session:
        document = await session.get(Document, document_id)
        if not document:
            raise HTTPException(status_code=404, detail="Document not found.")
        if extension == ".pdf":
            rows = await session.execute(
                text("SELECT COALESCE(source_page, page_number) AS page_number, "
                     "string_agg(content, ' ' ORDER BY page_number) AS content "
                     "FROM document_pages WHERE document_id = :id GROUP BY 1"), {"id": document_id},
            )
            problem = await asyncio.to_thread(_check_pdf, data, {r.page_number: r.content for r in rows})
            if problem and not force:
                raise HTTPException(status_code=409, detail=problem)

        # ASCII only (the file route puts the name in a header), and unique per document.
        safe_stem = re.sub(r"[^A-Za-z0-9 _()-]+", "", stem).strip()[:80] or "document"
        file_url, object_id = await storage.store_and_record(
            data, "manuals", f"{document_id.hex[-8:]}-{safe_stem}{extension}", CONTENT_TYPES[extension],
        )
        if not file_url or not object_id:
            raise HTTPException(status_code=500, detail="The file could not be stored.")
        document.object_id = object_id
        await session.commit()
    return {"status": "linked", "file_url": file_url}
