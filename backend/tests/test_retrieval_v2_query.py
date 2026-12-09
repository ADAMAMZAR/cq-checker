from app.repositories.retrieval_v2 import build_tsquery


def test_stopwords_are_dropped_and_terms_are_or_joined():
    assert build_tsquery("How do I reset my password?") == "reset | password"


def test_operators_and_quotes_in_user_text_cannot_reach_tsquery():
    assert build_tsquery("ab'cd | ef & !gh (ij):*") == "ab | cd | ef | gh | ij"


def test_duplicates_removed_and_order_kept():
    assert build_tsquery("bank bank details bank") == "bank | details"


def test_sourcing_synonyms_are_added():
    q = build_tsquery("How do I create an RFQ event?")
    assert q.startswith("create | rfq | event") and "tender" in q


def test_empty_and_stopword_only_queries_give_an_empty_string():
    assert build_tsquery("") == "" and build_tsquery("how do I") == ""
