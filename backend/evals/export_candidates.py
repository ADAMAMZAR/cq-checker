"""Export real questions to label for the golden set. Read-only.

Run from backend/:
    python -m evals.export_candidates --limit 100

Writes thumbs-down questions first, then the most frequent ones, as unreviewed
rows. The output contains user questions, so it goes to the ignored results folder.
"""

import argparse
import asyncio
import json
from pathlib import Path
from typing import List

from sqlalchemy import func, select

from app.db.session import close_engine, get_session_factory
from app.models.tables import ChatFeedback, ChatLog, ChatMessage

EVALS_DIR = Path(__file__).resolve().parent


async def _thumbs_down(session, limit: int) -> List[dict]:
    rows = await session.execute(
        select(ChatFeedback.reason, ChatMessage.session_id, ChatMessage.created_at)
        .join(ChatMessage, ChatMessage.id == ChatFeedback.message_id)
        .where(ChatFeedback.rating == "not_satisfied")
        .order_by(ChatFeedback.created_at.desc())
        .limit(limit)
    )
    found = []
    for reason, session_id, answered_at in rows.all():
        question = await session.scalar(
            select(ChatMessage.content)
            .where(ChatMessage.session_id == session_id, ChatMessage.role == "user",
                   ChatMessage.created_at <= answered_at)
            .order_by(ChatMessage.created_at.desc())
            .limit(1)
        )
        if question:
            found.append({"query": question, "source": "thumbs_down", "note": reason or ""})
    return found


async def _frequent(session, limit: int) -> List[dict]:
    rows = await session.execute(
        select(ChatLog.query_text, func.count().label("times"))
        .group_by(ChatLog.query_text)
        .order_by(func.count().desc())
        .limit(limit)
    )
    return [{"query": text, "source": "chat_logs", "note": f"asked {times} times"} for text, times in rows.all()]


async def export(limit: int) -> List[dict]:
    try:
        async with get_session_factory()() as session:
            candidates = await _thumbs_down(session, limit) + await _frequent(session, limit)
    finally:
        await close_engine()
    unique = {c["query"].strip().lower(): c for c in reversed(candidates)}
    ordered = [c for c in candidates if unique.get(c["query"].strip().lower()) is c][:limit]
    return [
        {"id": f"c{i:03d}", **c, "category": "no_region_same", "expected_regions": ["MY", "AU", "TW", "VN"],
         "expected_layout": "unified", "expected_pages": {}, "needs_review": True}
        for i, c in enumerate(ordered, 1)
    ]


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args(argv)
    rows = asyncio.run(export(args.limit))
    out = EVALS_DIR / "results" / "candidates.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"Wrote {len(rows)} candidates to {out}")


if __name__ == "__main__":
    main()
