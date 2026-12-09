import pytest
from pydantic import ValidationError

from app.schemas import RetrievalTestRequest
from app.services.rag.pipeline_v2 import override_regions
from app.services.rag.scope import resolve_scope


def test_request_defaults_to_v1_and_rejects_unknown_modes():
    assert RetrievalTestRequest(query="x").retrieval == "v1"
    assert RetrievalTestRequest(query="x", retrieval="v2").retrieval == "v2"
    with pytest.raises(ValidationError):
        RetrievalTestRequest(query="x", retrieval="v3")


def test_override_replaces_regions_and_keeps_language_fields():
    scope = override_regions(resolve_scope("如何重設密碼"), ["VN", "MY"])
    assert scope.target_regions == ["MY", "VN"] and scope.mode == "multi" and scope.reason == "override"
    assert scope.detected_lang == "zh-TW"


def test_override_with_nothing_valid_means_all_regions():
    assert override_regions(resolve_scope("hi"), ["XX"]).target_regions == ["MY", "AU", "TW", "VN"]
