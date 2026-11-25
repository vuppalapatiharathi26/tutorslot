from redis.asyncio import Redis

from app.core.config import get_settings


def create_redis() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=True, socket_timeout=3)