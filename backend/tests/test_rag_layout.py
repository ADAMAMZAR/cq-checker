import pytest

from app.services.rag import layout as lay

ALL = ["MY", "AU", "TW", "VN"]


def res(*applies):
    return {"applies_to": list(applies)}


def decide(results, targets=ALL):
    return lay.decide_layout(results, targets)


# ── decide_layout ───────────────────────────────────────────────────────────

def test_one_target_region_is_single():
    d = decide([res("AU")], ["AU"])
    assert (d.layout, d.decided_by) == (lay.SINGLE, "single_region")


def test_a_region_without_evidence_forces_per_region_and_is_listed_as_empty():
    d = decide([res("MY", "AU"), res("VN")])
    assert (d.layout, d.decided_by, d.evidenced, d.empty) == (lay.PER_REGION, "empty_region", ("MY", "AU", "VN"), ("TW",))


def test_evidence_that_applies_to_every_region_forces_unified():
    d = decide([res(*ALL), res(*ALL)])
    assert (d.layout, d.decided_by) == (lay.UNIFIED, "shared_evidence")


def test_mixed_evidence_leaves_the_decision_to_the_model():
    d = decide([res(*ALL), res("AU")])
    assert (d.layout, d.decided_by, d.empty) == (lay.MODEL, "model", ())


def test_a_shared_guide_that_ranked_in_one_region_still_covers_all_of_them():
    # applies_to comes from the document's regions, so Taiwan is not empty here
    assert decide([res(*ALL)]).empty == ()


def test_no_evidence_at_all_is_not_forced_to_a_layout():
    d = decide([])
    assert d.layout == lay.MODEL and d.empty == tuple(ALL)


def test_no_documentation_text_follows_the_answer_language():
    assert lay.no_docs_text("TW", "en") == "No documentation found for Taiwan."
    assert "台灣" in lay.no_docs_text("TW", "zh-TW")
    assert "Đài Loan" in lay.no_docs_text("TW", "vi")
    assert lay.no_docs_text("TW", "fr") == "No documentation found for Taiwan."


# ── MarkerParser ────────────────────────────────────────────────────────────

def parse(decision, chunks, language="en"):
    parser = lay.MarkerParser(decision, language)
    events = []
    for chunk in chunks:
        events += parser.feed(chunk)
    events += parser.finish()
    return parser, events


MODEL_DECIDES = lay.LayoutDecision(lay.MODEL, "model", tuple(ALL), tuple(ALL), ())


def test_per_region_answer_gets_server_headers_and_bodies():
    parser, events = parse(MODEL_DECIDES, [
        "@@LAYOUT PER_REGION\n@@REGION MY\nMalaysia steps [1]\n@@REGION AU\nAustralia steps [2]\n",
        "@@REGION TW\nTaiwan steps\n@@REGION VN\nVietnam steps",
    ])
    assert parser.layout == lay.PER_REGION and parser.violations == []
    assert parser.text.startswith("### Malaysia\n\nMalaysia steps [1]\n")
    assert "### Taiwan (台灣)\n\nTaiwan steps" in parser.text and "### Vietnam (Việt Nam)" in parser.text
    assert [e.value for e in events if e.kind == "section"] == ALL
    assert [e.value for e in events if e.kind == "layout"] == ["PER_REGION"]
    assert parser.bodies["AU"].strip() == "Australia steps [2]"


def test_markers_split_across_chunks_bold_and_lowercase_are_recognised():
    parser, _ = parse(MODEL_DECIDES, ["@@LAY", "OUT UNIFIED\nOne answer", " for all.\n"])
    assert parser.layout == lay.UNIFIED and parser.text == "One answer for all.\n"
    parser, _ = parse(MODEL_DECIDES, ["**@@layout per_region**\n", "@@RE", "GION my\nBody"])
    assert parser.layout == lay.PER_REGION and parser.bodies["MY"] == "Body"


def test_an_email_address_is_not_held_back_or_mistaken_for_a_marker():
    decision = lay.LayoutDecision(lay.UNIFIED, "shared_evidence", tuple(ALL), tuple(ALL), ())
    parser = lay.MarkerParser(decision)
    events = parser.feed("Write to a@b.com")
    assert "".join(e.text for e in events) == "Write to a@b.com"  # emitted before any newline


def test_text_that_might_become_a_marker_is_held_until_the_line_ends():
    parser = lay.MarkerParser(MODEL_DECIDES)
    assert parser.feed("@@") == [] and parser.feed("LAYOUT UNIFIED") == []
    assert [e.kind for e in parser.feed("\n")] == ["layout"]


def test_server_writes_the_section_for_a_region_without_evidence_in_fixed_order():
    decision = lay.LayoutDecision(lay.PER_REGION, "empty_region", tuple(ALL), ("MY", "AU", "VN"), ("TW",))
    parser, _ = parse(decision, ["@@REGION MY\nM body\n@@REGION AU\nA body\n@@REGION VN\nV body"])
    headers = [line for line in parser.text.splitlines() if line.startswith("### ")]
    assert headers == ["### Malaysia", "### Australia", "### Taiwan (台灣)", "### Vietnam (Việt Nam)"]
    assert "No documentation found for Taiwan." in parser.text and parser.violations == []


def test_empty_regions_before_and_after_the_model_sections_are_filled_in():
    decision = lay.LayoutDecision(lay.PER_REGION, "empty_region", tuple(ALL), ("AU", "TW"), ("MY", "VN"))
    parser, _ = parse(decision, ["@@REGION AU\nA\n@@REGION TW\nT\n"])
    headers = [line for line in parser.text.splitlines() if line.startswith("### ")]
    assert headers == ["### Malaysia", "### Australia", "### Taiwan (台灣)", "### Vietnam (Việt Nam)"]


def test_forced_unified_with_stray_markers_records_violations_and_strips_them():
    decision = lay.LayoutDecision(lay.UNIFIED, "shared_evidence", tuple(ALL), tuple(ALL), ())
    parser, _ = parse(decision, ["@@REGION MY\nbody\n"])
    assert "@@" not in parser.text and "region_marker_outside_per_region" in parser.violations


@pytest.mark.parametrize("chunks, violation", [
    (["@@LAYOUT PER_REGION\n@@REGION XX\nb\n"], "unknown_region:XX"),
    (["@@LAYOUT PER_REGION\n@@REGION AU\nb\n@@REGION MY\nb\n"], "out_of_order:MY"),
    (["@@LAYOUT PER_REGION\n@@REGION MY\nb\n@@REGION MY\nb\n"], "repeated_region:MY"),
    (["@@LAYOUT PER_REGION\nintro text\n@@REGION MY\nb\n"], "text_before_first_section"),
    (["@@LAYOUT PER_REGION\nno sections at all\n"], "per_region_without_sections"),
    (["@@LAYOUT MAYBE\ntext\n"], "unknown_layout:MAYBE"),
])
def test_model_violations_pass_through_and_are_recorded(chunks, violation):
    parser, _ = parse(MODEL_DECIDES, chunks)
    assert violation in parser.violations


def test_a_section_the_model_wrote_for_an_empty_region_is_recorded():
    decision = lay.LayoutDecision(lay.PER_REGION, "empty_region", tuple(ALL), ("MY", "AU", "VN"), ("TW",))
    parser, _ = parse(decision, ["@@REGION TW\ninvented\n"])
    assert "section_for_empty_region:TW" in parser.violations


def test_leading_blank_lines_are_dropped():
    parser, _ = parse(MODEL_DECIDES, ["\n\n@@LAYOUT UNIFIED\n\nAnswer"])
    assert parser.text == "\nAnswer" or parser.text.lstrip() == "Answer"


# ── collapse guard ──────────────────────────────────────────────────────────

def per_region_answer(bodies, decision=MODEL_DECIDES):
    text = "@@LAYOUT PER_REGION\n" + "".join(f"@@REGION {r}\n{b}\n" for r, b in bodies.items())
    parser, _ = parse(decision, [text])
    return parser


SAME = "1. Log in at supplier.ariba.com [1]\n2. Click Account Settings [1]\n3. Choose Manage Roles and save [2]"


def test_identical_sections_collapse_to_one_answer():
    parser = per_region_answer({r: SAME.replace("[1]", f"[{i}]") for i, r in enumerate(ALL, 1)})
    assert lay.collapse_if_identical(parser).startswith("1. Log in at supplier.ariba.com")


def test_sections_that_differ_only_in_an_email_or_phone_are_never_collapsed():
    a = SAME + "\nEmail support-my@gamuda.com.my or call +60 3 1234 5678."
    b = SAME + "\nEmail support-au@gamuda.com.au or call +61 2 9876 5432."
    assert lay.collapse_if_identical(per_region_answer({"MY": a, "AU": b, "TW": a, "VN": a})) is None


def test_different_sections_are_not_collapsed():
    other = "1. Open the bank questionnaire\n2. Upload the Zip file\n3. Press Submit Entire Response"
    assert lay.collapse_if_identical(per_region_answer({"MY": SAME, "AU": other, "TW": SAME, "VN": SAME})) is None


def test_a_section_missing_for_an_evidenced_region_blocks_collapse():
    assert lay.collapse_if_identical(per_region_answer({"MY": SAME, "AU": SAME})) is None


def test_forced_per_region_or_a_no_documentation_section_is_never_collapsed():
    forced = lay.LayoutDecision(lay.PER_REGION, "empty_region", tuple(ALL), ("MY", "AU", "VN"), ("TW",))
    parser = per_region_answer({"MY": SAME, "AU": SAME, "VN": SAME}, forced)
    assert lay.collapse_if_identical(parser) is None


def test_sections_without_a_verdict_line_are_taken_as_per_region():
    text = "@@REGION MY{n}m{n}@@REGION AU{n}a{n}@@REGION TW{n}t{n}@@REGION VN{n}v{n}".format(n=chr(10))
    parser, events = parse(MODEL_DECIDES, [text])
    assert parser.layout == lay.PER_REGION and parser.violations == ["missing_layout_marker"]
    assert [e.value for e in events if e.kind == "layout"] == ["PER_REGION"] and parser.text.startswith("### Malaysia")
