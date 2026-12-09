"""Compare two evaluation result files row by row.

Run from backend/:
    python -m evals.compare BASELINE.json NEW.json

Exits with 1 if any retrieval or routing result differs, which is how to prove that
a change leaves retrieval behaviour unchanged. Answer text is not compared.

The query embedding from the Gemini API drifts by about 0.001 between calls, which can
swap two results whose scores are nearly tied. A reordering of the same results is
therefore not a difference when the swapped results' scores are within TIE_TOLERANCE.
A different set of documents or pages is always a difference.
"""

import json
import sys
from typing import List


def _retrieval_key(row: dict) -> list:
    return [(h["document_id"], h["pages"], h["region"]) for h in row.get("retrieved") or []]


TIE_TOLERANCE = 0.005


def _is_tie_reordering(old: list, cur: list) -> bool:
    """Same results in a different order, with the results that traded places nearly tied."""
    def key(h):
        return (h["document_id"], tuple(h["pages"]), h["region"])
    if sorted(map(key, old)) != sorted(map(key, cur)) or len(set(map(key, old))) != len(old):
        return False
    old_score = {key(h): h.get("score") for h in old}
    for a, b in zip(old, cur):
        if key(a) != key(b):
            sa, sb = old_score[key(a)], old_score[key(b)]
            if sa is None or sb is None or abs(sa - sb) > TIE_TOLERANCE:
                return False
    return True


def differences(baseline: dict, new: dict) -> List[str]:
    old_rows = {r["id"]: r for r in baseline["rows"]}
    new_rows = {r["id"]: r for r in new["rows"]}
    problems = [f"{i}: missing from new run" for i in old_rows if i not in new_rows]
    problems += [f"{i}: not in baseline" for i in new_rows if i not in old_rows]
    for row_id in old_rows.keys() & new_rows.keys():
        old, cur = old_rows[row_id], new_rows[row_id]
        if old.get("invalid") or cur.get("invalid"):
            problems.append(f"{row_id}: invalid row (baseline {old.get('invalid')!r}, new {cur.get('invalid')!r})")
        elif old.get("target_regions") != cur.get("target_regions"):
            problems.append(f"{row_id}: routing {old.get('target_regions')} -> {cur.get('target_regions')}")
        elif _retrieval_key(old) != _retrieval_key(cur) and not _is_tie_reordering(
                old.get("retrieved") or [], cur.get("retrieved") or []):
            problems.append(f"{row_id}: retrieved pages differ")
    return sorted(problems)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(__doc__)
        return 2
    with open(args[0], encoding="utf-8") as a, open(args[1], encoding="utf-8") as b:
        problems = differences(json.load(a), json.load(b))
    for line in problems:
        print(line)
    print("identical retrieval and routing" if not problems else f"{len(problems)} difference(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
