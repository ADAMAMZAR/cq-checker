"""Ingest a question-per-heading markdown file, with a PDF to view and cite.

Each `##` question becomes one chunk. Citations open the PDF page the question is printed on.
Writes to the configured database and calls the configured Gemini key.

    python scripts/ingest_markdown_with_pdf.py faq.md faq.pdf --title "Ariba FAQ Reference" --regions MY,AU,TW,VN
"""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import close_engine  # noqa: E402
from app.services.ingest import ingest_document  # noqa: E402


async def main() -> int:
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("markdown", type=Path)
    args.add_argument("pdf", type=Path)
    args.add_argument("--title", required=True)
    args.add_argument("--regions", required=True, help="Comma separated, e.g. MY,AU")
    options = args.parse_args()
    try:
        result = await ingest_document(
            options.markdown.read_bytes(), options.title, options.markdown.name, "text/markdown",
            regions=options.regions.split(","), view_pdf=options.pdf.read_bytes(),
        )
    finally:
        await close_engine()
    print(result.status, result.document_id, result.message, f"cost ${float(result.cost_usd or 0):.4f}")
    return 1 if result.status == "failed" else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
