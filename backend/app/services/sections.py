"""Section map for a document: group consecutive pages by their heading.

Every page starts with a heading. A page that continues a section repeats the heading
with a marker such as "(Cont.)", "(續)" or "(tiếp theo)". No model is involved.
"""

import re
from dataclasses import dataclass
from typing import List, Optional, Sequence

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_APOSTROPHE = "['’‘`´?]"
_MARKER = re.compile(
    r"[\(（]\s*(?:cont(?:inued|['’‘`´?]?d)?\.?|續|续|續上|tiếp theo|tiếp)\s*[\)）]",
    re.IGNORECASE,
)
_MARKUP = re.compile(r"[*_`]+")
# "2.0 To Create RFI: Add Attachments" -> the part before the colon names the section, but only
# when it is long enough to be a section name and not a step or question number.
_MIN_PREFIX_CHARS = 8
_NUMBERED = re.compile(r"^(?:step|phase|q|bước|步驟)\s*\d+$|^[A-Za-z]*-?q?\d+$", re.IGNORECASE)


@dataclass(frozen=True)
class PageSection:
    section_id: int
    section_title: Optional[str]
    continues_prev: bool


def first_heading(content: str) -> Optional[str]:
    for line in (content or "").splitlines():
        if not line.strip():
            continue
        match = _HEADING.match(line)
        return match.group(1) if match else None
    return None


def has_continuation_marker(heading: str) -> bool:
    return bool(_MARKER.search(heading))


def section_label(heading: str) -> str:
    """The heading with markers and markup removed, cut to the section prefix before a colon."""
    text = re.sub(r"\s+", " ", _MARKER.sub("", _MARKUP.sub("", heading))).strip(" /|-:")
    prefix, colon, _ = text.partition(": ")
    prefix = prefix.strip()
    if colon and len(prefix) >= _MIN_PREFIX_CHARS and not _NUMBERED.match(prefix):
        return prefix
    return text


def normalize_heading(heading: str) -> str:
    return section_label(heading).casefold()


def build_section_map(page_contents: Sequence[str]) -> List[PageSection]:
    """One PageSection per page, in page order.

    A page continues the previous section when its heading carries a continuation marker,
    or repeats the previous page's heading, or has no heading at all (it cannot start a
    section it does not name). The first page always starts section 1.
    """
    result: List[PageSection] = []
    section_id = 0
    section_title: Optional[str] = None
    previous_key: Optional[str] = None
    for index, content in enumerate(page_contents):
        heading = first_heading(content)
        if heading is None:
            continues = index > 0
            key = previous_key
        else:
            key = normalize_heading(heading)
            continues = index > 0 and (has_continuation_marker(heading) or key == previous_key)
        if not continues:
            section_id += 1
            section_title = section_label(heading) if heading else None
        result.append(PageSection(section_id, section_title, continues))
        previous_key = key
    return result
