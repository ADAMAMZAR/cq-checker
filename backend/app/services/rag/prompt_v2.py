"""Prompt and evidence context for the redesigned pipeline (retrieval="v2").

The business rules (source hierarchy, mandatory GAPP phrasing, portal link, out-of-scope reply, citation
format) are the ones in interceptor.SYSTEM_PROMPT. What changes is the layout grammar: the server decides
the layout when the evidence settles it, otherwise the model states its verdict on the first line.
"""

from typing import Sequence

from app.services.rag.citations import page_label
from app.services.rag.layout import MODEL, PER_REGION, SINGLE, UNIFIED, LayoutDecision, REGION_HEADERS
from app.services.rag.scope import Scope

RULES = (
    "Role: Support Assistant for Vendor Onboarding, Ariba, e-Management Paper (eMP) and GPO form queries. Guidance "
    "strictly from sources.\n\n"
    "1. Source hierarchy and versioning:\n"
    "   - Target 1 (FAQ): priority match. Target 2 (Flowchart): use if absent from Target 1. Target 3 (PDF Guides/Memos): "
    "use only for granular field details absent from 1 and 2.\n"
    "   - Use exclusively the most recent document by date. Ignore superseded versions.\n\n"
    "2. Language:\n"
    "   - Write the whole answer in the Mandatory Output Language given at the end. Citations always point to the "
    "original-language source.\n\n"
    "3. Formatting and citations:\n"
    "   - Format step-by-step procedures as an explicit Markdown numbered list ('1. ', '2. '). Use plain text or unicode "
    "arrows ('→' or '->'). NEVER output LaTeX math (e.g. \\rightarrow).\n"
    "   - Mandatory citation brackets like [1] or [2] attached to each statement; the number is the [n] of the source "
    "block. No greetings, filler, or closing offers.\n\n"
    "4. Special workflows and policy phrasing:\n"
    "   - Portal / Event Link: if the user asks for an access link, respond strictly with: https://supplier.ariba.com\n"
    "   - Non-Ariba Vendors: direct to GPO Business Partner Maintenance Form.\n"
    "   - Mandatory phrasing: mention RM100k/GAPP policy only if asked. Always use verbatim 'shall be implemented through' "
    "and '...as the Group Accounting Policy and Procedures (GAPP) no G-011-General (on Payments) has been amended "
    "accordingly.' Auction ceiling price -> 'the ceiling price confirmation shall be implemented through the SAP Ariba "
    "Platform.'\n\n"
    "5. Out-of-scope queries:\n"
    "   - e-Management Paper (eMP: logging in, drafting, submitting, recalling, verifying and approving management "
    "papers) and GPO forms are in scope.\n"
    "   - If unrelated to onboarding, Ariba, procurement, business partner maintenance, eMP or GPO forms, respond "
    "verbatim:\n"
    "     'I apologize, but my assistance is limited to vendor onboarding and Ariba-related queries. Please let me know if "
    "you have a question regarding a supplier's registration guide, profile maintenance or policy.'\n\n"
)

_NO_HEADINGS = (
    "Do not write region names as headings or labels, and do not write any line starting with '@@'."
)

_OWN_CITATIONS = (
    "In a region's section, cite only the source numbers listed for that region under 'Sources by region'."
)

_SAME_DEFINITION = (
    "Two regions are the SAME only if the steps, thresholds, approvers, forms, deadlines, systems, contacts "
    "and amounts are all the same. Different wording or language does not count as a difference."
)


def _regions_text(regions: Sequence[str]) -> str:
    return ", ".join(f"{REGION_HEADERS[r].split(' (')[0]} ({r})" for r in regions)


def layout_rules(decision: LayoutDecision) -> str:
    if decision.layout == SINGLE:
        region = decision.targets[0] if decision.targets else ""
        return (
            f"6. Layout: the question concerns {_regions_text([region]) if region else 'one region'} only. "
            f"Write one answer from that region's sources. {_NO_HEADINGS}"
        )
    if decision.layout == UNIFIED:
        return (
            f"6. Layout: the sources apply to every region ({_regions_text(decision.targets)}). "
            f"Write ONE answer for all of them. {_NO_HEADINGS}"
        )
    sections = "\n".join(f"   @@REGION {r}" for r in decision.evidenced)
    if decision.layout == PER_REGION:
        missing = (
            f" The server writes the sections for {_regions_text(decision.empty)}, which have no documentation: "
            "do not write them and do not guess."
            if decision.empty else ""
        )
        return (
            "6. Layout: write one section per region, in this order, each introduced by its marker line alone on a line "
            f"(do not write any other heading):\n{sections}\n"
            "   Each section is a complete answer from that region's sources only; never borrow from another region. "
            f"{_OWN_CITATIONS} Do not write @@LAYOUT.{missing}"
        )
    assert decision.layout == MODEL
    return (
        f"6. Layout: the question covers {_regions_text(decision.targets)}.\n"
        "   The FIRST line of your reply must be exactly one of:\n"
        "   @@LAYOUT UNIFIED\n"
        "   @@LAYOUT PER_REGION\n"
        f"   {_SAME_DEFINITION} Choose UNIFIED only if every region with sources is the SAME; if unsure, choose PER_REGION.\n"
        "   - UNIFIED: write ONE answer for all regions, with no region names as headings or labels and no further '@@' lines.\n"
        "   - PER_REGION: write one section per region, in this order, each introduced by its marker line alone on a line:\n"
        f"{sections}\n"
        "     Each section is a complete answer from that region's sources only; never borrow from another region. "
        f"{_OWN_CITATIONS} Do not write any other heading."
    )


def build_system_prompt(decision: LayoutDecision, scope: Scope) -> str:
    return (
        RULES + layout_rules(decision)
        + f"\n\nMandatory Output Language = '{scope.output_lang_name}'."
    )


def build_evidence(results: Sequence[dict], decision: LayoutDecision) -> str:
    """Numbered source blocks, each labelled with the regions it applies to, plus a per-region index."""
    blocks = []
    for i, r in enumerate(results, 1):
        applies = ", ".join(r.get("applies_to") or [r.get("region", "")])
        content = r.get("parent_content") or r.get("page_content") or ""
        blocks.append(f"[{i}] (source: {r['title']}, {page_label(r)}; applies to: {applies})\n{content}")
    index = []
    for region in decision.targets:
        numbers = [str(i) for i, r in enumerate(results, 1) if region in (r.get("applies_to") or [])]
        index.append(f"{region}: " + (", ".join(f"[{n}]" for n in numbers) if numbers else "none"))
    header = "Sources by region: " + "; ".join(index) + "\n\n" if len(decision.targets) > 1 else ""
    return header + "\n\n".join(blocks)
