"""Load and validate the golden question set (one JSON object per line)."""

import json
from typing import List

REGIONS = ("MY", "AU", "TW", "VN")
LAYOUTS = ("single", "unified", "per_region")
CATEGORIES = ("single_region", "no_region_same", "no_region_different", "multi_region", "follow_up", "non_english")


def _validate_pages(row: dict) -> List[str]:
    errors = []
    pages_by_region = row.get("expected_pages")
    if not isinstance(pages_by_region, dict):
        return ["expected_pages must be an object keyed by region"]
    for region, refs in pages_by_region.items():
        if region not in REGIONS:
            errors.append(f"expected_pages has unknown region {region!r}")
        if not isinstance(refs, list):
            errors.append(f"expected_pages[{region!r}] must be a list")
            continue
        for ref in refs:
            if not isinstance(ref, dict) or not (ref.get("checksum") or ref.get("title")):
                errors.append(f"expected_pages[{region!r}] entry needs a checksum or title")
                continue
            pages = ref.get("pages")
            if not pages or not all(isinstance(p, int) and p > 0 for p in pages):
                errors.append(f"expected_pages[{region!r}] entry needs a list of page numbers")
    return errors


def validate_row(row: dict) -> List[str]:
    """Return the problems with one row; an empty list means it is valid."""
    errors = []
    for field in ("id", "query"):
        if not isinstance(row.get(field), str) or not row[field].strip():
            errors.append(f"{field} is required")
    if row.get("category") not in CATEGORIES:
        errors.append(f"category must be one of {', '.join(CATEGORIES)}")
    regions = row.get("expected_regions")
    if not isinstance(regions, list) or not regions or any(r not in REGIONS for r in regions):
        errors.append(f"expected_regions must be a non-empty list from {', '.join(REGIONS)}")
        regions = []
    layout = row.get("expected_layout")
    if layout not in LAYOUTS:
        errors.append(f"expected_layout must be one of {', '.join(LAYOUTS)}")
    elif regions and (layout == "single") != (len(regions) == 1):
        errors.append("expected_layout 'single' goes with exactly one expected region")
    for message in row.get("history", []):
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant") \
                or not isinstance(message.get("content"), str):
            errors.append("history entries need role (user/assistant) and content")
            break
    errors.extend(_validate_pages(row))
    if not errors and not row.get("needs_review"):
        missing = [r for r in regions if r not in row["expected_pages"]]
        if missing:
            errors.append(f"reviewed rows need expected_pages for {', '.join(missing)} (use [] for no document)")
    return errors


def load_golden(path: str) -> List[dict]:
    """Read a JSONL golden set. Raises ValueError listing every invalid line."""
    rows, problems, seen = [], [], set()
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as e:
                problems.append(f"line {number}: not valid JSON ({e.msg})")
                continue
            errors = validate_row(row)
            if row.get("id") in seen:
                errors.append(f"duplicate id {row['id']!r}")
            seen.add(row.get("id"))
            problems.extend(f"line {number}: {error}" for error in errors)
            rows.append(row)
    if problems:
        raise ValueError("Invalid golden set:\n" + "\n".join(problems))
    return rows
