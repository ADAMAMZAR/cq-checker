"""Find which page of a PDF each question chunk of its markdown version came from."""

import bisect
import re
import unicodedata
from typing import List, Sequence

from app.services.sections import first_heading

# A trailing "(topic)" is added to headings for retrieval and is not printed in the PDF.
_TOPIC = re.compile(r"\s*\([^()]*\)\s*$")


class SourcePageError(ValueError):
    pass


def _normalise(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).lower()


def locate_source_pages(chunks: Sequence[str], pdf_pages: Sequence[str]) -> List[int]:
    """The 1-based PDF page on which each chunk's heading appears.

    Chunks must be in the order of the PDF. Raises SourcePageError rather than guess.
    """
    starts, parts, offset = [], [], 0
    for page in pdf_pages:
        text = _normalise(page)
        starts.append(offset)
        parts.append(text)
        offset += len(text)
    full = "".join(parts)

    pages, position = [], 0
    for number, chunk in enumerate(chunks, 1):
        heading = first_heading(chunk)
        key = _normalise(_TOPIC.sub("", heading)) if heading else ""
        if not key:
            raise SourcePageError(f"Chunk {number} has no heading to find in the PDF.")
        found = full.find(key, position)
        if found < 0:
            raise SourcePageError(f"Chunk {number} ('{heading}') was not found in the PDF after the previous one.")
        position = found + len(key)
        pages.append(bisect.bisect_right(starts, found))
    return pages


def pdf_page_texts(data: bytes) -> List[str]:
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        return [page.get_text() for page in pdf]
