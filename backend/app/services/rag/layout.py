"""Answer layout for multi-region questions: decide it, parse the model's markers, guard the result.

Three pieces, all pure so they can be tested without a model:

  * `decide_layout`: settles the layout from the evidence alone when it can. A region with no
    evidence forces PER_REGION; evidence that applies to every target region forces UNIFIED;
    otherwise the model decides.
  * `MarkerParser`: turns the model's `@@LAYOUT` / `@@REGION` lines into typed events while the
    answer streams. The server writes the region headers, so they are consistent and in fixed order,
    and a region with no evidence gets a server-written "no documentation" section, not model text.
    Inside a region's section it drops citation numbers of sources written for other regions.
  * `collapse_if_identical`: after a model-decided PER_REGION answer, merges sections that say the
    same thing, unless their exact details (emails, phones, amounts...) differ.
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Sequence, Set, Tuple

from app.services.rag.scope import REGION_ORDER
from app.services.page_details import extract_details

SINGLE, UNIFIED, PER_REGION, MODEL = "SINGLE", "UNIFIED", "PER_REGION", "MODEL"

REGION_HEADERS = {
    "MY": "Malaysia",
    "AU": "Australia",
    "TW": "Taiwan (台灣)",
    "VN": "Vietnam (Việt Nam)",
}
_NAMES_BY_LANGUAGE = {
    "en": {"MY": "Malaysia", "AU": "Australia", "TW": "Taiwan", "VN": "Vietnam"},
    "zh-TW": {"MY": "馬來西亞", "AU": "澳洲", "TW": "台灣", "VN": "越南"},
    "vi": {"MY": "Malaysia", "AU": "Úc", "TW": "Đài Loan", "VN": "Việt Nam"},
}
_NO_DOCS = {
    "en": "No documentation found for {name}.",
    "zh-TW": "找不到{name}的相關文件。",
    "vi": "Không tìm thấy tài liệu cho {name}.",
}
COLLAPSE_SIMILARITY = 0.9


@dataclass(frozen=True)
class LayoutDecision:
    layout: str  # SINGLE | UNIFIED | PER_REGION | MODEL (the model decides)
    decided_by: str  # single_region | empty_region | shared_evidence | model
    targets: Tuple[str, ...]
    evidenced: Tuple[str, ...]  # target regions with evidence, in fixed order
    empty: Tuple[str, ...]  # target regions with none: the server writes their sections


def decide_layout(results: Sequence[dict], targets: Sequence[str]) -> LayoutDecision:
    """Layout from the evidence alone, or MODEL when the evidence does not settle it.

    `applies_to` on each result is the regions its documents are written for (see selection.applies_to).
    """
    ordered = tuple(r for r in REGION_ORDER if r in targets)
    evidenced = tuple(r for r in ordered if any(r in res.get("applies_to", []) for res in results))
    empty = tuple(r for r in ordered if r not in evidenced)
    if len(ordered) <= 1:
        return LayoutDecision(SINGLE, "single_region", ordered, evidenced, empty)
    if empty and evidenced:
        return LayoutDecision(PER_REGION, "empty_region", ordered, evidenced, empty)
    if results and all(set(ordered) <= set(res.get("applies_to", [])) for res in results):
        return LayoutDecision(UNIFIED, "shared_evidence", ordered, evidenced, empty)
    return LayoutDecision(MODEL, "model", ordered, evidenced, empty)


def foreign_sources(results: Sequence[dict], targets: Sequence[str]) -> Dict[str, Set[int]]:
    """For each region, the source numbers that exist but are not written for it."""
    return {
        region: {i for i, r in enumerate(results, 1) if region not in (r.get("applies_to") or [])}
        for region in targets
    }


def no_docs_text(region: str, language: str) -> str:
    lang = language if language in _NO_DOCS else "en"
    return _NO_DOCS[lang].format(name=_NAMES_BY_LANGUAGE[lang][region])


# ── streaming parser ────────────────────────────────────────────────────────

_MARKER = re.compile(r"^[\s*_#>\-]*@@\s*(LAYOUT|REGION)\s*[:=]?\s*([A-Za-z_]+)[\s*_]*$", re.IGNORECASE)
_STRIP = "\t *_#>-"
_IN_TEXT_CITATION = re.compile(r"([ \t]*)\[([\d \t,]+)\]")
_UNFINISHED_CITATION = re.compile(r"[ \t]*(\[[\d \t,]*)?$")  # may still turn into one with the next chunk


@dataclass
class Event:
    kind: str  # "text" | "layout" | "section"
    text: str = ""
    value: str = ""


@dataclass
class MarkerParser:
    decision: LayoutDecision
    language: str = "en"
    foreign: Dict[str, Set[int]] = field(default_factory=dict)  # see foreign_sources
    removed_citations: List[str] = field(default_factory=list)  # "VN:1": source 1 was cited under Vietnam
    layout: Optional[str] = None  # what the answer actually is, once known
    violations: List[str] = field(default_factory=list)
    text: str = ""  # everything the user sees, header lines included
    bodies: Dict[str, str] = field(default_factory=dict)
    _held: str = ""
    _region: Optional[str] = None
    _written: List[str] = field(default_factory=list)
    _started: bool = False

    def __post_init__(self):
        if self.decision.layout != MODEL:
            self.layout = self.decision.layout

    # -- public ---------------------------------------------------------------
    def feed(self, chunk: str) -> List[Event]:
        self._held += chunk
        events: List[Event] = []
        while True:
            newline = self._held.find("\n")
            if newline == -1:
                break
            line, self._held = self._held[:newline], self._held[newline + 1:]
            events += self._line(line + "\n")
        if self._held and not self._could_be_marker(self._held):
            cut = len(self._held)
            if self._region is not None:
                cut = _UNFINISHED_CITATION.search(self._held).start()
            events += self._emit(self._held[:cut])
            self._held = self._held[cut:]
        return events

    def finish(self) -> List[Event]:
        events: List[Event] = []
        if self._held:
            events += self._line(self._held)
            self._held = ""
        if self.layout == PER_REGION:
            events += self._server_sections(after=None)
        if self.layout == PER_REGION and not [r for r in self._written if r not in self.decision.empty]:
            self.violations.append("per_region_without_sections")
        return events

    # -- internals ------------------------------------------------------------
    @staticmethod
    def _could_be_marker(partial: str) -> bool:
        core = partial.lstrip(_STRIP)
        return core == "" or "@@".startswith(core[:2]) or core.startswith("@@")

    def _line(self, line: str) -> List[Event]:
        match = _MARKER.match(line.rstrip("\n"))
        if not match:
            return self._emit(line)
        kind, value = match.group(1).upper(), match.group(2).upper()
        return self._layout_marker(value) if kind == "LAYOUT" else self._region_marker(value)

    def _layout_marker(self, value: str) -> List[Event]:
        if value not in (UNIFIED, PER_REGION):
            self.violations.append(f"unknown_layout:{value}")
            return []
        if self.layout is not None and self.layout != value:
            self.violations.append(f"layout_marker_disagrees:{value}")
        elif self.decision.layout != MODEL and self.layout == value:
            self.violations.append("unneeded_layout_marker")
        self.layout = value
        return [Event("layout", value=value)]

    def _region_marker(self, region: str) -> List[Event]:
        if region not in self.decision.targets:
            self.violations.append(f"unknown_region:{region}")
            return []
        events: List[Event] = []
        if self.layout is None:
            # The model skipped the verdict line but is plainly writing sections: take it as PER_REGION.
            self.violations.append("missing_layout_marker")
            self.layout = PER_REGION
            events.append(Event("layout", value=PER_REGION))
        if self.layout != PER_REGION:
            self.violations.append("region_marker_outside_per_region")
            return []
        if region in self._written:
            self.violations.append(f"repeated_region:{region}")
            return []
        if region in self.decision.empty:
            self.violations.append(f"section_for_empty_region:{region}")
        order = {r: i for i, r in enumerate(REGION_ORDER)}
        if self._written and order[region] < order[self._written[-1]]:
            self.violations.append(f"out_of_order:{region}")
        events += self._server_sections(after=region)
        events += self._header(region)
        return events

    def _server_sections(self, after: Optional[str]) -> List[Event]:
        """Server-written sections for regions without evidence, in place in the fixed order."""
        order = {r: i for i, r in enumerate(REGION_ORDER)}
        events: List[Event] = []
        for region in self.decision.empty:
            if region in self._written:
                continue
            if after is None or order[region] < order[after]:
                events += self._header(region)
                events += self._emit(no_docs_text(region, self.language) + "\n")
        return events

    def _header(self, region: str) -> List[Event]:
        self._written.append(region)
        self._region = region
        prefix = "" if not self._started else "\n"
        return [Event("section", value=region), *self._emit(f"{prefix}### {REGION_HEADERS[region]}\n\n", header=True)]

    def _own_citations(self, text: str) -> str:
        """`text` without the numbers of sources that belong to other regions than the current section."""
        foreign = self.foreign.get(self._region, set())

        def keep(match: re.Match) -> str:
            numbers = [int(n) for n in re.findall(r"\d+", match.group(2))]
            own = [n for n in numbers if n not in foreign]
            if len(own) == len(numbers):
                return match.group(0)
            self.removed_citations += [f"{self._region}:{n}" for n in numbers if n in foreign]
            return f"{match.group(1)}[{', '.join(map(str, own))}]" if own else ""

        return _IN_TEXT_CITATION.sub(keep, text)

    def _emit(self, text: str, header: bool = False) -> List[Event]:
        if self._region is not None and not header:
            text = self._own_citations(text)
        if not text:
            return []
        if not self._started and not text.strip():
            return []  # no leading blank lines
        if (not header and self.layout == PER_REGION and self._region is None and text.strip()
                and "text_before_first_section" not in self.violations):
            self.violations.append("text_before_first_section")
        self._started = True
        self.text += text
        if self._region is not None and not header:
            self.bodies[self._region] = self.bodies.get(self._region, "") + text
        return [Event("text", text=text)]


# ── collapse guard ──────────────────────────────────────────────────────────

_CITATION = re.compile(r"\[[\d\s,]+\]")


def _normalize(body: str) -> str:
    return re.sub(r"\s+", " ", _CITATION.sub("", body)).strip().lower()


def collapse_if_identical(parser: MarkerParser) -> Optional[str]:
    """The single shared answer when a model-decided PER_REGION answer repeats itself, else None.

    Never collapses when a region has no documentation (that would hide the gap), when the layout was
    forced by the evidence, or when the sections differ in any exact detail such as an email or phone.
    """
    decision = parser.decision
    if parser.layout != PER_REGION or decision.decided_by != "model" or decision.empty:
        return None
    sections = {r: b for r, b in parser.bodies.items() if b.strip()}
    if len(sections) < 2 or set(sections) != set(decision.evidenced):
        return None
    regions = list(sections)
    for i, a in enumerate(regions):
        for b in regions[i + 1:]:
            if extract_details(_CITATION.sub("", sections[a])) != extract_details(_CITATION.sub("", sections[b])):
                return None
            if SequenceMatcher(None, _normalize(sections[a]), _normalize(sections[b])).ratio() < COLLAPSE_SIMILARITY:
                return None
    return sections[regions[0]].strip()
