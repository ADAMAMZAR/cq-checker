"""Gemini Embedding 2 via direct REST.

Bypasses the google-generativeai SDK (broken on Python 3.14). Uses Matryoshka
output_dimensionality=1536. Falls back to a deterministic pseudo-embedding when
no API key is configured (dev/test only — clearly marked).
"""

import hashlib
import logging
import time
from typing import List

import requests

from app.config import settings

logger = logging.getLogger(__name__)

BATCH_SIZE = 32
EMBEDDING_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"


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


def _call_gemini_embedding(texts: List[str]) -> List[List[float]]:
    model = settings.gemini_embedding_model
    dim = settings.gemini_embedding_dim
    url = EMBEDDING_ENDPOINT.format(model=model) + f"?key={settings.gemini_api_key}"

    payload = {
        "requests": [
            {
                "model": f"models/{model}",
                "content": {"parts": [{"text": t}]},
                "outputDimensionality": dim,
            }
            for t in texts
        ]
    }
    resp = requests.post(url, json=payload, timeout=60)
    resp.raise_for_status()
    body = resp.json()

    embeddings = []
    for item in body.get("embeddings", []):
        values = item.get("values", [])
        embeddings.append([float(v) for v in values])
    return embeddings


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Embed a list of texts. Returns a list of 1536-dim vectors."""
    if not texts:
        return []

    if not settings.gemini_api_key:
        logger.warning("GEMINI_API_KEY not set — using pseudo-embeddings (dev/test only).")
        return [pseudo_embedding(t, settings.gemini_embedding_dim) for t in texts]

    results: List[List[float]] = []
    for i in range(0, len(texts), BATCH_SIZE):
        batch = texts[i:i + BATCH_SIZE]
        try:
            results.extend(_call_gemini_embedding(batch))
        except Exception as e:
            logger.error(f"Gemini embedding failed ({e}) — falling back to pseudo-embeddings.")
            results.extend([pseudo_embedding(t, settings.gemini_embedding_dim) for t in batch])
    return results


def embed_text(text: str) -> List[float]:
    vecs = embed_texts([text])
    return vecs[0] if vecs else []


DOCUMENT_BATCH_SIZE = 8
_RETRY_STATUSES = (429, 500, 503)


def embed_documents(texts: List[str]) -> List[List[float]]:
    """Embed page texts for the v2 index (taskType RETRIEVAL_DOCUMENT). Raises on any failure.

    Unlike `embed_texts` there is no pseudo-vector fallback: a page with a fake vector would be
    indexed and silently never match, so a failed embedding must fail the ingest instead.
    """
    if not texts:
        return []
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not set; cannot embed documents.")
    model, dim = settings.gemini_embedding_model, settings.gemini_embedding_dim
    # The key goes in a header: exception texts quote the URL, and ingest errors are shown to the user.
    url = EMBEDDING_ENDPOINT.format(model=model)
    headers = {"x-goog-api-key": settings.gemini_api_key}
    vectors: List[List[float]] = []
    for start in range(0, len(texts), DOCUMENT_BATCH_SIZE):
        batch = texts[start:start + DOCUMENT_BATCH_SIZE]
        payload = {"requests": [
            {"model": f"models/{model}", "content": {"parts": [{"text": t}]},
             "outputDimensionality": dim, "taskType": "RETRIEVAL_DOCUMENT"}
            for t in batch
        ]}
        for attempt in range(6):
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=90)
            except requests.RequestException as e:
                resp, failure = None, type(e).__name__
            else:
                if resp.status_code == 200:
                    break
                failure = f"HTTP {resp.status_code}"
            if (resp is not None and resp.status_code not in _RETRY_STATUSES) or attempt == 5:
                raise RuntimeError(f"Embedding failed: {failure}.")
            time.sleep(min(30, 2 ** attempt))
        got = [[float(v) for v in item.get("values", [])] for item in resp.json().get("embeddings", [])]
        if len(got) != len(batch) or any(len(v) != dim for v in got):
            raise RuntimeError("Embedding response has the wrong shape.")
        vectors.extend(got)
    return vectors
