from app.services.page_details import extract_details, same_details


def test_emails_urls_and_phones_are_normalised():
    d = extract_details("Write to Support@Ariba.com. Visit https://www.Ariba.com/help/ or call +61 2 9876 5432.")
    assert d == {"email:support@ariba.com", "url:ariba.com/help", "tel:61298765432"}


def test_same_email_is_not_read_as_a_url_or_phone():
    assert extract_details("mail a.b@x.com.au") == {"email:a.b@x.com.au"}


def test_amounts_across_currencies_and_formatting():
    d = extract_details("Limit RM 5,000 or AUD 1000.50, fee 20 USD, NT$300")
    assert d == {"amt:RM5000", "amt:AUD1000.50", "amt:20USD", "amt:NT$300"}


def test_form_codes():
    assert extract_details("Fill in GPO0001 and form GPO-BP then BP-2020") >= {"code:GPO0001"}


def test_translated_pages_with_identical_details_match_and_different_ones_do_not():
    en = "Contact support@gamuda.com.my or +60 3 1234 5678 for help."
    zh = "如需協助，請聯絡 support@gamuda.com.my 或致電 +60 3 1234 5678。"
    other = "Contact support@gamuda.com.au or +61 2 9876 5432 for help."
    assert same_details(en, zh)
    assert not same_details(en, other)


def test_pages_without_details_compare_equal_but_not_to_a_page_with_details():
    assert same_details("Click Next.", "點選下一步")
    assert not same_details("Click Next.", "Click Next, then email a@b.com")


def test_page_numbers_and_small_numbers_are_not_details():
    assert extract_details("Step 3 of 12 on page 5. Pages 5-18. In 2020, 30 days.") == frozenset()
