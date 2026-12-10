"""TEMPORARY tests for the file-linking endpoints: a PDF must match the stored pages."""

from unittest.mock import patch

import fitz
import pytest
from fastapi import HTTPException

from app.api.v1 import file_links

PAGE_ONE = "register supplier account portal questionnaire submit invitation email password company address bank details form"
PAGE_TWO = "approval workflow category manager reviews documents certificate expiry renewal notification status dashboard sourcing event"


def _pdf(*pages):
    doc = fitz.open()
    for body in pages:
        doc.new_page().insert_textbox(fitz.Rect(50, 50, 500, 700), body)
    return doc.tobytes()


def test_the_matching_pdf_is_accepted():
    assert file_links._check_pdf(_pdf(PAGE_ONE, PAGE_TWO), {1: PAGE_ONE, 2: PAGE_TWO}) == ""


def test_a_different_page_count_is_reported():
    assert "has 1 pages but the document has 2" in file_links._check_pdf(_pdf(PAGE_ONE), {1: PAGE_ONE, 2: PAGE_TWO})


def test_another_document_with_the_same_page_count_is_reported():
    other = "zebra giraffe elephant mountain river forest valley desert island ocean glacier volcano canyon meadow prairie lagoon"
    assert "does not match" in file_links._check_pdf(_pdf(other, other), {1: PAGE_ONE, 2: PAGE_TWO})


def test_a_file_that_is_not_a_pdf_is_refused():
    with pytest.raises(HTTPException):
        file_links._check_pdf(b"not a pdf", {1: PAGE_ONE})


def test_the_endpoints_are_off_in_production():
    with patch.object(file_links.settings, "environment", "production"), pytest.raises(HTTPException) as caught:
        file_links._local_only()
    assert caught.value.status_code == 404
