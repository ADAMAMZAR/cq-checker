"""Gemini Embedding 2 via direct REST.

Bypasses the google-generativeai SDK (broken on Python 3.14). Uses Matryoshka
output_dimensionality=1536.

Calls share one HTTP session: reusing the connection halves the time of a query embedding.
A failed call raises `EmbeddingError`. The only stand-in vector left is the deterministic
pseudo-embedding used when no API key is configured at all (offline development and tests).
"""

import hashlib
import logging
import threading
import time
from collections import OrderedDict
from typing import List, Optional

import requests

from app.config import settings

logger = logging.getLogger(__name__)

BATCH_SIZE = 32
DOCUMENT_BATCH_SIZE = 8
EMBEDDING_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"
QUERY_CACHE_SIZE = 256
_RETRY_STATUSES = (429, 500, 503)

_session = requests.Session()
_query_cache: "OrderedDict[tuple, tuple]" = OrderedDict()
_query_cache_lock = threading.Lock()


class EmbeddingError(RuntimeError):
    """The embedding API did not return usable vectors."""


def pseudo_embedding(text: str, dim: int = 1536) -> List[float]:
    """Deterministic hash-based vector. NOT a real semantic embedding.

    Used only when GEMINI_API_KEY is absent, so tests/dev can run offline.
    """
    vector = []
    for i in range(dim):
        h = hashlib.sha256(f"{text}::{i}".encode("utf-8")).hexdigest()
        val = (int(h[:8], 16) / 0xFFFFFFFF) * 2.0 - 1.0
        vector.append(round(val, 6))
    return vector


def _post(
    texts: List[str], *, task_type: Optional[str] = None, timeout: int = 90, attempts: int = 6, backoff: float = 1.0,
) -> List[List[float]]:
    """One batch request. The key goes in a header and errors never quote exception text,
    because both the URL and that text can end up in logs or in messages shown to users."""
    model, dim = settings.gemini_embedding_model, settings.gemini_embedding_dim
    item = {"model": f"models/{model}", "outputDimensionality": dim}
    if task_type:
        item["taskType"] = task_type
    payload = {"requests": [{**item, "content": {"parts": [{"text": t}]}} for t in texts]}
    url = EMBEDDING_ENDPOINT.format(model=model)
    headers = {"x-goog-api-key": settings.gemini_api_key}
    for attempt in range(attempts):
        try:
            resp = _session.post(url, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as e:  # includes a kept-alive connection the server has closed
            failure, retryable = type(e).__name__, True
        else:
            if resp.status_code == 200:
                break
            failure, retryable = f"HTTP {resp.status_code}", resp.status_code in _RETRY_STATUSES
        if not retryable or attempt == attempts - 1:
            raise EmbeddingError(f"Embedding failed: {failure}.")
        time.sleep(min(30, backoff * 2 ** attempt))
    vectors = [[float(v) for v in e.get("values", [])] for e in resp.json().get("embeddings", [])]
    if len(vectors) != len(texts) or any(len(v) != dim for v in vectors):
        raise EmbeddingError("Embedding response has the wrong shape.")
    return vectors


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Embed a list of texts. Returns a list of 1536-dim vectors. Raises `EmbeddingError`."""
    if not texts:
        return []

    if not settings.gemini_api_key:
        logger.warning("GEMINI_API_KEY not set — using pseudo-embeddings (dev/test only).")
        return [pseudo_embedding(t, settings.gemini_embedding_dim) for t in texts]

    results: List[List[float]] = []
    for i in range(0, len(texts), BATCH_SIZE):
        results.extend(_post(texts[i:i + BATCH_SIZE]))
    return results


def embed_text(text: str) -> List[float]:
    """Embed one text, usually a question: short retries, and repeats are answered from memory."""
    if not settings.gemini_api_key:
        return embed_texts([text])[0]
    key = (settings.gemini_embedding_model, settings.gemini_embedding_dim, text)
    with _query_cache_lock:
        if key in _query_cache:
            _query_cache.move_to_end(key)
            return list(_query_cache[key])
    vector = _post([text], timeout=10, attempts=3, backoff=0.25)[0]
    with _query_cache_lock:
        _query_cache[key] = tuple(vector)
        while len(_query_cache) > QUERY_CACHE_SIZE:
            _query_cache.popitem(last=False)
    return vector


def clear_query_cache() -> None:
    with _query_cache_lock:
        _query_cache.clear()


def embed_documents(texts: List[str]) -> List[List[float]]:
    """Embed page texts for the v2 index (taskType RETRIEVAL_DOCUMENT). Raises on any failure.

    A missing key is also a failure here: a page indexed with a stand-in vector would never match.
    """
    if not texts:
        return []
    if not settings.gemini_api_key:
        raise EmbeddingError("GEMINI_API_KEY is not set; cannot embed documents.")
    vectors: List[List[float]] = []
    for start in range(0, len(texts), DOCUMENT_BATCH_SIZE):
        vectors.extend(_post(texts[start:start + DOCUMENT_BATCH_SIZE], task_type="RETRIEVAL_DOCUMENT"))
    return vectors
