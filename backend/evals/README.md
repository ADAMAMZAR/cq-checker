# RAG evaluation

Baseline measurement for the assistant, so later changes can be compared with it.
Run all commands from `backend/`.

## 1. Label questions

`golden.jsonl` holds one question per line. The rows shipped here are examples:
their expected regions and layouts are guesses, and they have no expected pages.
Replace them with real labels.

| Field | Meaning |
|---|---|
| `id` | Unique |
| `query` | The question |
| `history` | Optional earlier messages, `{"role", "content"}` |
| `category` | `single_region`, `no_region_same`, `no_region_different`, `multi_region`, `follow_up`, `non_english` |
| `expected_regions` | From `MY`, `AU`, `TW`, `VN` |
| `expected_layout` | `single` (one region), `unified` or `per_region` |
| `expected_pages` | Per region, a list of `{"checksum", "title", "pages"}`. Use `[]` if the region has no document |
| `needs_review` | `true` keeps the row out of scored runs |

Identify a document by `checksum` (`object_storage.checksum`), which is the same
in every copy of the database. `title` is a readable label, and is used for
matching only when there is no checksum. A document shared by several regions is
listed under each of them.

Region rule for labelling: a question in Chinese is answered from Taiwan docs, one in Vietnamese from Vietnam docs, and an English question with no region named gets all four regions. A region named in the question wins.

To start from real questions (reads `chat_logs` and `chat_feedback`):

    python -m evals.export_candidates --limit 120

## 2. Run

    python -m evals.run_eval --mode retrieval
    python -m evals.run_eval --mode full
    python -m evals.run_eval --mode full --judge

Results go to `evals/results/` (not committed). Runs use the database and API key
in `.env`, make paid Gemini calls, and write nothing to the database. Rows where
an embedding or generation call failed are marked invalid and left out of the
averages.

## Reading the numbers

- `layout_correct` uses a heuristic: a region name used as a header means
  per-region. Spot-check answers in the result file.
- `citation_precision` compares only the page each source records. When an answer
  has no `[n]` markers, the pipeline attaches the top retrieved passages.
- `hit_output_cap` compares reported output tokens with the 768 cap. It can miss a
  cut-off answer if the model spends part of the cap on thinking, or returns no
  usage data. Check answers that end mid-sentence.
- `cost_usd` uses the rates in `app/services/rag/client.py` and excludes
  embeddings and the judge. Token counts are recorded for recalculation.
- Latency here skips the cache lookup, history and database writes. Use
  `chat_logs.ttft_ms` and `chat_logs.stage_ms` for production timings.

## Production timings

Apply the migration before deploying this code, or chat logging and the Cost
Analytics chat tab will fail:

    alembic upgrade head
