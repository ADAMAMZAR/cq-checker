"""Query scope: which regions to search and which language to answer in. Deterministic, no model call.

Rules (decided with the product owner):
  * A region named in the question wins, in any language. Several named regions are all searched.
  * Otherwise the language decides: Chinese -> Taiwan, Vietnamese -> Vietnam.
  * An English question that names no region searches all four.

The old router matched substrings, so "update my profile" routed to Malaysia and "auction" to
Australia. Names here match on word boundaries, and two-letter codes only as uppercase tokens.
"""

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Pattern, Sequence

from app.services.region_router import CHINESE_PATTERN, VIETNAMESE_PATTERN

REGION_ORDER = ("MY", "AU", "TW", "VN")

_NAMES: Dict[str, str] = {
    "MY": r"malaysia|malaysian|kuala lumpur|selangor|ringgit|馬來西亚|馬來西亞|马来西亚|má lai|ma-lai-xi-a",
    "AU": r"australia|australian|sydney|melbourne|brisbane|perth|canberra|澳洲|澳大利亞|úc",
    "TW": r"taiwan|taiwanese|taipei|台灣|臺灣|台湾|新台幣|臺灣",
    "VN": r"vietnam|viet nam|vietnamese|hanoi|ho chi minh|saigon|việt nam|hà nội|sài gòn",
}
# Codes and currencies. Case-sensitive: "MY" is a region, "my" is a pronoun.
_CODES: Dict[str, str] = {
    "MY": r"(?<![A-Za-z])(?:MY|MYR)(?![A-Za-z])|(?<![A-Za-z])RM\s?\d",
    "AU": r"(?<![A-Za-z])(?:AU|AUD)(?![A-Za-z])|A\$",
    "TW": r"(?<![A-Za-z])(?:TW|TWD|NTD)(?![A-Za-z])|NT\$",
    "VN": r"(?<![A-Za-z])(?:VN|VND)(?![A-Za-z])|₫",
}

_WORD_NAMES: Dict[str, Pattern] = {
    # Word boundaries do not exist between CJK characters, so lookarounds on ASCII letters are used.
    r: re.compile(rf"(?<![A-Za-z])(?:{p})(?![A-Za-z])", re.IGNORECASE) for r, p in _NAMES.items()
}
_CODE_PATTERNS: Dict[str, Pattern] = {r: re.compile(p) for r, p in _CODES.items()}


@dataclass(frozen=True)
class Scope:
    target_regions: List[str]
    explicit_regions: List[str]
    mode: str  # "single" when exactly one region is searched, else "multi"
    reason: str  # "explicit" | "language" | "default"
    detected_lang: str  # "en" | "zh-TW" | "vi"
    output_lang_name: str
    user_asked_in_english: bool

    @property
    def detected_region(self) -> str:
        """Single region code for the prompt's routing directive; "GENERAL" when several are searched."""
        return self.target_regions[0] if self.mode == "single" else "GENERAL"


def _is_shouting(text: str) -> bool:
    letters = [c for c in text if c.isalpha() and c.isascii()]
    return len(letters) > 3 and all(c.isupper() for c in letters)


def _ordered(found) -> List[str]:
    return [r for r in REGION_ORDER if r in found]


def explicit_regions(query: str) -> List[str]:
    text = query or ""
    found = {region for region, pattern in _WORD_NAMES.items() if pattern.search(text)}
    if not _is_shouting(text):  # in ALL CAPS, "MY PROFILE" is not Malaysia
        found |= {region for region, pattern in _CODE_PATTERNS.items() if pattern.search(text)}
    return _ordered(found)


def resolve_scope(query: str) -> Scope:
    text = query or ""
    has_vietnamese = bool(VIETNAMESE_PATTERN.search(text))
    has_chinese = bool(CHINESE_PATTERN.search(text))
    if has_vietnamese:
        lang, lang_name = "vi", "Vietnamese (Tiếng Việt)"
    elif has_chinese:
        lang, lang_name = "zh-TW", "Traditional Chinese (繁體中文)"
    else:
        lang, lang_name = "en", "English"

    named = explicit_regions(text)
    if named:
        targets, reason = named, "explicit"
    elif has_vietnamese:
        targets, reason = ["VN"], "language"
    elif has_chinese:
        targets, reason = ["TW"], "language"
    else:
        targets, reason = list(REGION_ORDER), "default"
    return Scope(
        target_regions=targets,
        explicit_regions=named,
        mode="single" if len(targets) == 1 else "multi",
        reason=reason,
        detected_lang=lang,
        output_lang_name=lang_name,
        user_asked_in_english=lang == "en",
    )


_MAX_FOLLOW_UP_TERMS = 2


def earlier_question(query: str, history: Optional[Sequence[dict]] = None) -> Optional[str]:
    """The previous user question, when `query` looks like a follow-up that depends on it.

    A follow-up such as "And in Taiwan?" has no topic words of its own: at most two significant terms.
    """
    from app.repositories.retrieval_v2 import build_tsquery

    terms = [t for t in build_tsquery(query).split(" | ") if t]
    if len(terms) > _MAX_FOLLOW_UP_TERMS:
        return None
    return next((m["content"] for m in reversed(history or []) if m.get("role") == "user" and m.get("content")), None)


def search_text(query: str, history: Optional[Sequence[dict]] = None) -> str:
    """The text to embed and keyword-search for `query`: the earlier question first, when it is a follow-up.

    The region filter still comes from `resolve_scope(query)` alone.
    """
    previous = earlier_question(query, history)
    return f"{previous} {query}" if previous else query
