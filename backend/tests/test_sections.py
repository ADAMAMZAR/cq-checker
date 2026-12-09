from app.services.sections import build_section_map, normalize_heading


def _map(*pages):
    return [(s.section_id, s.section_title, s.continues_prev) for s in build_section_map(list(pages))]


def test_cont_marker_continues_section_and_title_drops_marker():
    assert _map("# B. New User", "# B. New User (Cont.)\n\nx", "# C. Next\n") == [
        (1, "B. New User", False), (1, "B. New User", True), (2, "C. Next", False)]


def test_marker_variants_in_zh_vi_and_apostrophes():
    assert normalize_heading("01 SAP Ariba 新用戶 (續) / SAP Ariba New User (cont’d)") == \
        normalize_heading("01 SAP Ariba 新用戶 / SAP Ariba New User")
    assert normalize_heading("Bước 2 (tiếp theo)") == normalize_heading("Bước 2")
    assert normalize_heading("Step (cont?d)") == "step"


def test_same_heading_repeated_without_marker_continues():
    assert [c for _, _, c in _map("# A", "# A", "# B")] == [False, True, False]


def test_page_without_heading_continues_previous_but_not_first_page():
    assert _map("plain text", "# A", "no heading") == [
        (1, None, False), (2, "A", False), (2, "A", True)]


def test_each_faq_question_page_is_its_own_section():
    assert [s for s, _, _ in _map("# FAQ", "## **Q1: a?**", "## **Q2: b?**")] == [1, 2, 3]


def test_heading_must_be_first_line_and_unrelated_marker_text_is_kept():
    assert _map("Intro\n# Later heading", "# Cont. Policy")[1] == (2, "Cont. Policy", False)


def test_colon_prefix_groups_pages_only_when_it_is_a_section_name():
    pages = ["# 2.0 To Create RFI: Add Attachments", "# 2.0 To Create RFI: Publish Event", "# 3.0 To Create RFP: Template"]
    assert _map(*pages) == [(1, "2.0 To Create RFI", False), (1, "2.0 To Create RFI", True), (2, "3.0 To Create RFP", False)]
    # step and question numbers are too short to be a section
    assert [s for s, _, _ in _map("# Step 1: Open", "# Step 1: Click", "## **BU-Q1: a**", "## **BU-Q1: b**")] == [1, 2, 3, 4]
