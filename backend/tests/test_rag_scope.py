import pytest

from app.services.rag.scope import earlier_question, resolve_scope, search_text


@pytest.mark.parametrize("query, regions, reason", [
    ("How do I update my profile?", ["MY", "AU", "TW", "VN"], "default"),
    ("How do I join the auction event?", ["MY", "AU", "TW", "VN"], "default"),
    ("What is the RM 500 limit?", ["MY"], "explicit"),
    ("How do I self-register in Australia?", ["AU"], "explicit"),
    ("How do I add a user in Malaysia and Vietnam?", ["MY", "VN"], "explicit"),
    ("Is there a difference between MY and AU?", ["MY", "AU"], "explicit"),
    ("Pay in NT$ or VND?", ["TW", "VN"], "explicit"),
    ("And in Taiwan?", ["TW"], "explicit"),
    ("MY PROFILE IS LOCKED", ["MY", "AU", "TW", "VN"], "default"),
    ("如何重設 Ariba 密碼？", ["TW"], "language"),
    ("Làm thế nào để đặt lại mật khẩu Ariba?", ["VN"], "language"),
    ("馬來西亞的供應商如何註冊？", ["MY"], "explicit"),
    ("Cach dang ky tai Australia?", ["AU"], "explicit"),
])
def test_scope_regions_and_reason(query, regions, reason):
    scope = resolve_scope(query)
    assert scope.target_regions == regions
    assert scope.reason == reason


def test_mode_language_and_prompt_fields():
    one = resolve_scope("如何重設 Ariba 密碼？")
    assert (one.mode, one.detected_region, one.detected_lang, one.user_asked_in_english) == ("single", "TW", "zh-TW", False)
    assert "Traditional Chinese" in one.output_lang_name
    many = resolve_scope("How do I reset my password?")
    assert (many.mode, many.detected_region, many.detected_lang) == ("multi", "GENERAL", "en")


def test_substring_names_do_not_match():
    for query in ("Where is the Austrian office?", "This is a mydomain issue", "Authentication fails"):
        assert resolve_scope(query).reason == "default"


def test_empty_query_defaults_to_all_regions():
    assert resolve_scope("").target_regions == ["MY", "AU", "TW", "VN"]


def test_vietnamese_word_dong_does_not_add_vietnam_to_another_region():
    scope = resolve_scope("Tôi đồng ý với quy trình ở Malaysia")
    assert scope.target_regions == ["MY"]


HISTORY = [{"role": "user", "content": "How do I self-register as a supplier in Australia?"},
           {"role": "assistant", "content": "Open the link."}]


def test_short_follow_up_borrows_the_previous_user_question():
    assert search_text("And in Taiwan?", HISTORY) == "How do I self-register as a supplier in Australia? And in Taiwan?"


def test_a_question_with_its_own_topic_is_left_alone():
    assert search_text("How do I reset my password in Taiwan?", HISTORY) == "How do I reset my password in Taiwan?"


def test_follow_up_without_history_is_unchanged():
    assert search_text("And in Taiwan?", []) == "And in Taiwan?"
    assert search_text("And in Taiwan?", None) == "And in Taiwan?"


def test_earlier_question_is_only_given_to_questions_that_need_it():
    assert earlier_question("And in Taiwan?", HISTORY) == "How do I self-register as a supplier in Australia?"
    assert earlier_question("How do I reset my password in Taiwan?", HISTORY) is None
    assert earlier_question("And in Taiwan?", []) is None
