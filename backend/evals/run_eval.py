"""Run the golden set against the live RAG pipeline.

Run from backend/:
    python -m evals.run_eval --mode retrieval     # no answer generation
    python -m evals.run_eval --mode full
    python -m evals.run_eval --mode retrieval --retrieval v2    # redesigned retrieval

Reads documents from the configured database. Writes nothing to it: the semantic
cache and all logging are switched off.
"""

import argparse
import asyncio
import json
import logging
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from sqlalchemy import select

from app.config import settings
from app.db.session import close_engine, get_session_factory
from app.models.tables import Document, ObjectStorage
from app.services.rag import orchestrator
from app.services.rag.client import STREAM_MAX_OUTPUT_TOKENS, _get_client
from app.services.rag.tracing import elapsed_ms
from evals import metrics
from evals.golden import load_golden

EVALS_DIR = Path(__file__).resolve().parent

JUDGE_PROMPT = """You check whether an answer is supported by the passages it was written from.
Reply with JSON: {"faithful": true or false, "unsupported_claims": [strings]}.
faithful is true only if every factual claim in the answer is stated in the passages.
"""


class _EmbeddingFailures(logging.Handler):
    """Counts embedding errors, after which the pipeline silently uses fake vectors."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.count = 0

    def emit(self, record):
        self.count += 1


async def load_documents() -> Dict[str, dict]:
    async with get_session_factory()() as session:
        result = await session.execute(
            select(Document.id, Document.title, ObjectStorage.checksum)
            .outerjoin(ObjectStorage, ObjectStorage.id == Document.object_id)
        )
        return {str(doc_id): {"title": title, "checksum": checksum} for doc_id, title, checksum in result.all()}


async def _run_pipeline(row: dict, mode: str, trace: dict, retrieval: str = "v1") -> dict:
    history = row.get("history", [])
    if mode == "retrieval":
        start = time.monotonic()
        await orchestrator._prepare(row["query"], None, history=history, use_cache=False, trace=trace, retrieval=retrieval)
        trace["total_ms"] = elapsed_ms(start)
        return {}
    final = {}
    async for event in orchestrator.answer_query_stream(
        row["query"], history=history, use_cache=False, persist=False, trace=trace, retrieval=retrieval,
    ):
        if event.get("done"):
            final = event
    return final


def judge_faithfulness(answer: str, context: str, model: str) -> dict:
    response = _get_client().models.generate_content(
        model=model,
        contents=f"Passages:\n{context}\n\nAnswer:\n{answer}",
        config={"system_instruction": JUDGE_PROMPT, "temperature": 0, "response_mime_type": "application/json"},
    )
    return json.loads(response.text)


async def evaluate_row(row: dict, documents: Dict[str, dict], failures: _EmbeddingFailures, args) -> dict:
    trace: dict = {}
    failures_before = failures.count
    result = {"id": row["id"], "category": row["category"], "query": row["query"]}
    try:
        final = await _run_pipeline(row, args.mode, trace, args.retrieval)
    except Exception as e:
        return {**result, "invalid": f"pipeline error: {type(e).__name__}: {e}"}

    expected, unresolved = metrics.expected_page_sets(row, documents)
    intercepted = trace.get("path") == "interceptor"
    routed = [] if intercepted else metrics.routed_regions(trace.get("target_regions"))
    result.update(
        {key: trace.get(key) for key in (
            "path", "detected_region", "target_regions", "retrieved", "ttft_ms", "total_ms",
            "input_tokens", "output_tokens", "cost_usd", "llm_error",
            "breadth", "rerank_fallback", "rerank_error", "candidates", "pages_by_region", "empty_regions",
            "expanded_pages", "collapsed_pages", "budget_dropped_pages",
            "layout_decision", "layout_decided_by", "layout", "layout_violations", "layout_collapsed", "max_output_tokens")},
        stage_ms=trace.get("stage_ms", {}),
        routing_correct=None if intercepted else set(routed) == set(row["expected_regions"]),
        **metrics.score_retrieval(expected, metrics.retrieved_page_set(trace.get("retrieved", []))),
    )

    if unresolved:
        result["invalid"] = f"expected documents not found: {', '.join(unresolved)}"
    elif failures.count > failures_before:
        result["invalid"] = "embedding call failed, retrieval used fake vectors"
    elif trace.get("llm_error"):
        result["invalid"] = f"generation failed: {trace['llm_error']}"

    if args.mode == "full" and final:
        answer = final["answer"]
        layout = metrics.classify_layout(answer, routed)
        result.update(
            answer=answer,
            sources=[{k: s.get(k) for k in ("document_id", "title", "page_number")} for s in final["sources"]],
            layout=layout,
            header_regions=metrics.header_regions(answer),
            layout_correct=metrics.layout_matches(answer, routed, row["expected_layout"], row["expected_regions"]),
            citation_precision=metrics.citation_precision(final["sources"], expected),
            hit_output_cap=(trace.get("output_tokens") or 0) >= (trace.get("max_output_tokens") or STREAM_MAX_OUTPUT_TOKENS),
        )
        context = final.get("debug_tracing", {}).get("prompt_context_fed_to_gemini")
        if args.judge and context and not result.get("invalid"):
            try:
                verdict = judge_faithfulness(answer, context, args.judge_model)
                result.update(faithful=bool(verdict["faithful"]),
                              unsupported_claims=verdict.get("unsupported_claims", []))
            except Exception as e:
                result["judge_error"] = f"{type(e).__name__}: {e}"
    return result


def _git_sha() -> str:
    def git(*arguments):
        return subprocess.run(["git", *arguments], capture_output=True, text=True, cwd=EVALS_DIR).stdout.strip()

    sha = git("rev-parse", "--short", "HEAD") or "unknown"
    return f"{sha}-dirty" if git("status", "--porcelain") else sha


async def run(rows: List[dict], args) -> dict:
    failures = _EmbeddingFailures()
    logging.getLogger("app.services.embeddings").addHandler(failures)
    try:
        documents = await load_documents()
        # Discarded: the first request pays for opening connections and clients.
        try:
            await _run_pipeline(rows[0], args.mode, {}, args.retrieval)
        except Exception as e:
            # The same row runs again below, where its error is recorded.
            logging.getLogger(__name__).warning("Warm-up failed: %s", type(e).__name__)
        results = []
        for number, row in enumerate(rows, 1):
            results.append(await evaluate_row(row, documents, failures, args))
            print(f"[{number}/{len(rows)}] {row['id']} {results[-1].get('invalid', 'ok')}".encode(
                "ascii", "replace").decode())
    finally:
        await close_engine()
    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(),
        "mode": args.mode,
        "retrieval": args.retrieval,
        "chat_model": settings.gemini_chat_model,
        "embedding_model": settings.gemini_embedding_model,
        "summary": metrics.summarize(results),
        "rows": results,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--golden", default=str(EVALS_DIR / "golden.jsonl"))
    parser.add_argument("--mode", choices=("retrieval", "full"), default="retrieval")
    parser.add_argument("--retrieval", choices=("v1", "v2"), default="v1", help="v1 = current pipeline, v2 = redesigned retrieval")
    parser.add_argument("--include-unreviewed", action="store_true", help="also run rows marked needs_review")
    parser.add_argument("--judge", action="store_true", help="LLM faithfulness check (full mode, extra cost)")
    parser.add_argument("--judge-model", default=settings.gemini_extraction_model)
    parser.add_argument("--out", help="result file (default: evals/results/<timestamp>-<mode>.json)")
    args = parser.parse_args(argv)

    rows = load_golden(args.golden)
    if not args.include_unreviewed:
        rows = [r for r in rows if not r.get("needs_review")]
    if not rows:
        print("No reviewed questions. Review rows in the golden set, or pass --include-unreviewed.")
        return 1
    if not settings.gemini_api_key:
        print("GEMINI_API_KEY is not set: retrieval would run on fake vectors.")
        return 1

    report = asyncio.run(run(rows, args))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.out) if args.out else EVALS_DIR / "results" / f"{stamp}-{args.mode}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
