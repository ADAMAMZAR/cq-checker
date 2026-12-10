"""Tests for Gemini Embedding 2 (REST)."""

import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.modules['google._upb._message'] = None
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"

from unittest.mock import MagicMock, patch

import pytest

from app.services import embeddings


def _response(count, status=200):
    resp = MagicMock(status_code=status)
    resp.json.return_value = {"embeddings": [{"values": [0.1] * 1536} for _ in range(count)]}
    return resp


def test_pseudo_embedding_dim_and_deterministic():
    a = embeddings.pseudo_embedding("hello", dim=1536)
    b = embeddings.pseudo_embedding("hello", dim=1536)
    c = embeddings.pseudo_embedding("world", dim=1536)
    assert len(a) == 1536
    assert a == b
    assert a != c
    assert all(-1.0 <= v <= 1.0 for v in a)


def test_embed_texts_fallback_without_key():
    with patch("app.config.settings.gemini_api_key", ""):
        vecs = embeddings.embed_texts(["one", "two"])
    assert len(vecs) == 2
    assert len(vecs[0]) == 1536


def test_embed_texts_calls_gemini_rest_with_the_key_in_a_header():
    with patch("app.config.settings.gemini_api_key", "g-test"), \
            patch.object(embeddings._session, "post", return_value=_response(2)) as post:
        vecs = embeddings.embed_texts(["a", "b"])
    assert len(vecs) == 2
    assert len(vecs[0]) == 1536
    post.assert_called_once()
    assert "g-test" not in post.call_args.args[0]
    assert post.call_args.kwargs["headers"] == {"x-goog-api-key": "g-test"}


def test_a_failed_call_raises_instead_of_returning_stand_in_vectors():
    with patch("app.config.settings.gemini_api_key", "g-test"), patch.object(embeddings.time, "sleep"), \
            patch.object(embeddings._session, "post", return_value=_response(0, status=429)):
        with pytest.raises(embeddings.EmbeddingError, match="HTTP 429"):
            embeddings.embed_texts(["a"])
        with pytest.raises(embeddings.EmbeddingError):
            embeddings.embed_text("a")


def test_a_dropped_connection_is_retried():
    outcomes = [embeddings.requests.ConnectionError("closed"), _response(1)]
    with patch("app.config.settings.gemini_api_key", "g-test"), patch.object(embeddings.time, "sleep"), \
            patch.object(embeddings._session, "post", side_effect=outcomes) as post:
        assert len(embeddings.embed_text("a")) == 1536
    assert post.call_count == 2


def test_a_repeated_question_is_embedded_once():
    with patch("app.config.settings.gemini_api_key", "g-test"), \
            patch.object(embeddings._session, "post", return_value=_response(1)) as post:
        first = embeddings.embed_text("how do I register")
        first.append(1.0)  # a caller changing its copy must not change the cached one
        assert len(embeddings.embed_text("how do I register")) == 1536
    post.assert_called_once()


def test_embed_texts_empty():
    assert embeddings.embed_texts([]) == []
