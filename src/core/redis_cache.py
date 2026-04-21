import json
from typing import Any

import redis.asyncio as aioredis
from loguru import logger

from src.core.config import settings

_redis: aioredis.Redis | None = None


def _get_client() -> aioredis.Redis | None:
    global _redis
    if _redis is None:
        try:
            _redis = aioredis.from_url(
                settings.redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
        except Exception as exc:
            logger.warning("redis_cache | client init failed: {}", exc)
    return _redis


async def cache_get(key: str) -> Any | None:
    client = _get_client()
    if client is None:
        return None
    try:
        raw = await client.get(key)
        return json.loads(raw) if raw is not None else None
    except Exception as exc:
        logger.warning("redis_cache | GET {} failed: {}", key, exc)
        return None


async def cache_set(key: str, value: Any, ttl_seconds: int) -> None:
    client = _get_client()
    if client is None:
        return
    try:
        await client.set(key, json.dumps(value), ex=ttl_seconds)
    except Exception as exc:
        logger.warning("redis_cache | SET {} failed: {}", key, exc)


async def redis_ping() -> bool:
    client = _get_client()
    if client is None:
        return False
    try:
        return bool(await client.ping())
    except Exception:
        return False
