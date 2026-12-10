"""Answer cache keyed by everything the answer depends on.

A cached answer is reused only for a request with the same retrieval version, models, prompts,
searched regions, question language and corpus version. Inside that scope it is matched by the
normalised question first, then (optionally) by near-identical meaning. The stored answer comes
back with its own sources and layout.

The cache never breaks a chat request: if it cannot be read or written it is skipped.
"""

import hashlib
import inspect
import logging
from dataclasses import dataclass
from typing import List, Optional, Sequence

from app.config import settings
from app.repositories.cache import CacheRepository
from app.services.rag import interceptor, layout, prompt_v2
from app.services.rag.interceptor import normalize_query

logger = logging.getLogger(__name__)

# Editing a prompt or the layout rules changes this, which retires the answers written with the old ones.
PROMPT_FINGERPRINT = hashlib.sha1(
    "".join(inspect.getsource(module) for module in (interceptor, prompt_v2, layout)).encode("utf-8")
).hexdigest()[:10]


@dataclass(frozen=True)
class CacheKey:
    scope: str
    query: str


async def make_key(
    factory, query: str, *, retrieval: str, regions: Optional[Sequence[str]], language: str,
) -> Optional[CacheKey]:
    try:
        async with factory() as session:
            version = await CacheRepository(session).corpus_version()
    except Exception as e:
        logger.warning(f"Answer cache is off: no corpus version ({type(e).__name__}). Run `alembic upgrade head`.")
        return None
    scope = "|".join((
        retrieval, settings.gemini_chat_model, settings.gemini_embedding_model, PROMPT_FINGERPRINT,
        ",".join(sorted(regions or [])) or "ALL", language, str(version),
    ))
    return CacheKey(scope, normalize_query(query))


async def find_exact(factory, key: CacheKey):
    try:
        async with factory() as session:
            return await CacheRepository(session).find_exact(key.scope, key.query, settings.query_cache_ttl_days)
    except Exception as e:
        logger.warning(f"Answer cache read failed: {type(e).__name__}")
        return None


async def find_similar(factory, key: CacheKey, embedding: List[float]):
    threshold = settings.query_cache_semantic_threshold
    if not threshold:
        return None
    try:
        async with factory() as session:
            return await CacheRepository(session).find_cached(
                embedding, key.scope, threshold=threshold, ttl_days=settings.query_cache_ttl_days,
            )
    except Exception as e:
        logger.warning(f"Answer cache read failed: {type(e).__name__}")
        return None


async def store(
    factory, key: CacheKey, query: str, answer: str, embedding: List[float],
    sources: Optional[List[dict]], layout_name: Optional[str],
) -> None:
    try:
        async with factory() as session:
            await CacheRepository(session).put(
                query, answer, embedding, scope_key=key.scope, query_norm=key.query,
                sources=sources or [], layout=layout_name,
            )
    except Exception as e:
        logger.warning(f"Answer cache write failed: {type(e).__name__}")
