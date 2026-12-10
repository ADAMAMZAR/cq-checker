"""Repository for the answer cache (`query_cache`). Every lookup is limited to one scope key."""

from typing import List, Optional

from sqlalchemy import select, func, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tables import QueryCache

_COLUMNS = "id, query_text, cached_response, created_at, hit_count, sources, layout"


class CacheRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def corpus_version(self) -> int:
        """Counter that database triggers raise on every change to documents or pages."""
        result = await self.session.execute(text("SELECT version FROM corpus_state"))
        return result.scalar_one()

    async def put(
        self, query_text: str, cached_response: str, query_embedding: Optional[List[float]] = None, *,
        scope_key: str, query_norm: str, sources: Optional[List[dict]] = None, layout: Optional[str] = None,
    ) -> QueryCache:
        await self._evict_expired()
        await self.session.execute(
            text("DELETE FROM query_cache WHERE scope_key = :scope AND query_norm = :query"),
            {"scope": scope_key, "query": query_norm},
        )
        record = QueryCache(
            query_text=query_text,
            cached_response=cached_response,
            query_embedding=query_embedding,
            scope_key=scope_key,
            query_norm=query_norm,
            sources=sources,
            layout=layout,
        )
        self.session.add(record)
        await self.session.commit()
        return record

    async def find_exact(self, scope_key: str, query_norm: str, ttl_days: Optional[int] = None) -> Optional[QueryCache]:
        """The answer stored for this exact normalised question in this scope."""
        params = {"scope": scope_key, "query": query_norm}
        return await self._fetch("scope_key = :scope AND query_norm = :query", "created_at DESC", params, ttl_days)

    async def find_cached(
        self, query_embedding: List[float], scope_key: str, threshold: float = 0.95, ttl_days: Optional[int] = None,
    ) -> Optional[QueryCache]:
        """The closest answer in this scope with cosine similarity above `threshold`."""
        vector = f"CAST('[{','.join(str(float(v)) for v in query_embedding)}]' AS vector(1536))"
        where = f"scope_key = :scope AND 1 - (query_embedding <=> {vector}) > :threshold"
        params = {"scope": scope_key, "threshold": threshold}
        return await self._fetch(where, f"query_embedding <=> {vector} ASC", params, ttl_days)

    async def _fetch(self, where: str, order: str, params: dict, ttl_days: Optional[int]) -> Optional[QueryCache]:
        if ttl_days is not None:
            where += " AND created_at > now() - make_interval(days => :ttl_days)"
            params = {**params, "ttl_days": ttl_days}
        result = await self.session.execute(
            text(f"SELECT {_COLUMNS} FROM query_cache WHERE {where} ORDER BY {order} LIMIT 1"), params,
        )
        row = result.fetchone()
        if row is None:
            return None
        # Count the hit and stamp last_hit_at for analytics / LRU eviction.
        await self.session.execute(
            update(QueryCache)
            .where(QueryCache.id == row[0])
            .values(hit_count=QueryCache.hit_count + 1, last_hit_at=func.now())
        )
        await self.session.commit()
        return QueryCache(
            id=row[0], query_text=row[1], cached_response=row[2], created_at=row[3], hit_count=row[4],
            sources=row[5], layout=row[6],
        )

    async def _evict_expired(self, ttl_days: Optional[int] = None) -> int:
        """Lazily delete cache rows older than the TTL (default from config)."""
        from app.config import settings
        ttl = ttl_days if ttl_days is not None else settings.query_cache_ttl_days
        result = await self.session.execute(
            text("DELETE FROM query_cache WHERE created_at < now() - make_interval(days => :ttl)"),
            {"ttl": ttl},
        )
        await self.session.commit()
        return result.rowcount or 0

    async def clear_all(self) -> int:
        result = await self.session.execute(select(func.count(QueryCache.id)))
        count = result.scalar() or 0
        await self.session.execute(text("DELETE FROM query_cache"))
        await self.session.commit()
        return count
