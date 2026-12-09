from app.repositories.retrieval_v2 import Candidate
from app.services.rag import selection as sel


def cand(page_id, region, rrf=0.5, doc="d1", page=1, section=1, cluster=None):
    return Candidate(page_id=page_id, document_id=doc, page_number=page, title=f"Doc {doc}", region=region,
                     doc_regions=[region], doc_type="guide", section_id=section, section_title="S", summary_en="s",
                     keywords_en=[], cluster_id=cluster, rrf=rrf, dense_rank=1, keyword_rank=None, dense_distance=0.1)


def page(page_id, doc="d1", number=1, regions=("MY",), relevance=2.0, chars=100, section=1, cluster=None, language="en",
         doc_regions=None):
    return sel.Page(page_id=page_id, document_id=doc, page_number=number, title=f"Doc {doc}", section_id=section,
                    cluster_id=cluster, regions=set(regions), doc_regions=list(doc_regions or regions), relevance=relevance,
                    chars=chars, content="x" * chars, language=language)


def test_keep_pages_uses_rated_2_and_3_then_falls_back_to_rated_1_for_an_empty_region():
    cands = [cand("a", "MY"), cand("b", "AU", rrf=0.9), cand("c", "AU", rrf=0.4), cand("d", "AU", rrf=0.3),
             cand("e", "AU", rrf=0.2), cand("f", "AU", rrf=0.1)]
    kept = sel.keep_pages(cands, {"a": 3, "b": 1, "c": 1, "d": 1, "e": 1, "f": 1}, ["MY", "AU"])
    assert kept == {"a": 3, "b": 1, "c": 1, "d": 1}  # AU had nothing rated 2+, so its best three rated-1 pages


def test_narrow_questions_never_expand_and_procedures_expand_on_a_rated_3_page_or_two_kept_pages():
    one_rated_3 = [page("a", relevance=3.0)]
    two_rated_2 = [page("a", number=1), page("b", number=2)]
    one_rated_2 = [page("a", relevance=2.0)]
    assert sel.sections_to_expand(one_rated_3, "narrow") == set()
    assert sel.sections_to_expand(one_rated_3, "procedure") == {("d1", 1)}
    assert sel.sections_to_expand(two_rated_2, "broad") == {("d1", 1)}
    assert sel.sections_to_expand(one_rated_2, "procedure") == set()


def test_fill_section_keeps_kept_pages_and_takes_the_nearest_up_to_the_cap():
    assert sel.fill_section(list(range(1, 6)), [2]) == [1, 2, 3, 4, 5]
    assert sel.fill_section(list(range(1, 31)), [10, 11], cap=6) == [8, 9, 10, 11, 12, 13]
    assert sel.fill_section(list(range(1, 31)), [1, 30], cap=2) == [1, 30]  # kept pages are never dropped


def test_collapse_keeps_one_page_per_cluster_and_records_what_it_covers():
    en = page("a", doc="d1", regions=("AU",), cluster="c1", language="en")
    vi = page("b", doc="d2", regions=("VN",), cluster="c1", language="vi", relevance=3.0)
    other = page("c", doc="d3", regions=("TW",), cluster=None)
    kept, collapsed = sel.collapse_clusters([vi, en, other], ["AU", "VN", "TW"])
    assert collapsed == 1 and {p.page_id for p in kept} == {"a", "c"}
    keeper = next(p for p in kept if p.page_id == "a")
    assert keeper.regions == {"AU", "VN"} and keeper.relevance == 3.0
    assert keeper.covers == [{"document_id": "d2", "title": "Doc d2", "page": 1, "regions": ["VN"], "doc_regions": ["VN"]}]


def test_pages_of_one_document_in_a_cluster_are_not_collapsed():
    a, b = page("a", number=1, cluster="c1"), page("b", number=2, cluster="c1")
    kept, collapsed = sel.collapse_clusters([a, b], ["MY"])
    assert collapsed == 0 and len(kept) == 2


def test_budget_drops_expanded_pages_first_from_the_heaviest_region():
    pages = [page("a", regions=("MY",), relevance=3.0, chars=400), page("b", number=2, regions=("MY",), relevance=0.5, chars=400),
             page("c", doc="d2", regions=("AU",), relevance=0.5, chars=100)]
    kept, dropped = sel.apply_budget(pages, budget_chars=600)
    assert dropped == 1 and {p.page_id for p in kept} == {"a", "c"}  # MY held the most text; its expanded page went


def test_build_results_stitches_contiguous_runs_and_splits_gaps():
    pages = [page("a", number=1, relevance=3.0), page("b", number=2, relevance=0.5), page("c", number=5, relevance=2.0)]
    results = sel.build_results(pages, ["MY"])
    assert [(r["page_number_start"], r["page_number_end"]) for r in results] == [(1, 2), (5, 5)]
    first = results[0]
    assert first["page_number"] == 1 and first["seed_pages"] == [1] and first["context_pages"] == [1, 2]
    assert first["parent_content"].startswith("--- Page 1 ---") and first["region"] == "MY" and first["regions"] == ["MY"]


def test_results_are_ordered_by_region_then_relevance():
    pages = [page("a", doc="d1", regions=("VN",), relevance=3.0), page("b", doc="d2", regions=("MY",), relevance=2.0),
             page("c", doc="d3", regions=("MY",), relevance=3.0)]
    assert [r["document_id"] for r in sel.build_results(pages, ["MY", "VN"])] == ["d3", "d2", "d1"]


def test_applies_to_comes_from_document_regions_not_from_whose_search_list_the_page_was_in():
    shared = page("a", regions=("MY",), doc_regions=("MY", "AU", "TW", "VN"))  # ranked only in Malaysia's search
    only_au = page("b", doc="d2", regions=("AU",), doc_regions=("AU",))
    assert sel.applies_to([shared], ["MY", "AU", "TW", "VN"]) == ["MY", "AU", "TW", "VN"]
    assert sel.applies_to([only_au], ["MY", "AU", "TW", "VN"]) == ["AU"]
    assert sel.build_results([shared], ["MY", "AU", "TW", "VN"])[0]["applies_to"] == ["MY", "AU", "TW", "VN"]


def test_a_covered_page_adds_its_regions_to_what_the_evidence_applies_to():
    en = page("a", doc="d1", regions=("AU",), doc_regions=("AU",), cluster="c1", language="en")
    vi = page("b", doc="d2", regions=("VN",), doc_regions=("VN",), cluster="c1", language="vi")
    kept, _ = sel.collapse_clusters([en, vi], ["AU", "VN"])
    assert sel.applies_to(kept, ["AU", "VN"]) == ["AU", "VN"]
