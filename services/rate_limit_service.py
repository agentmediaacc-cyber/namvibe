import logging
import os
import sys
import time
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_REDIS = None
_use_redis = False
_in_memory_buckets = {}

REDIS_URL = os.getenv("REDIS_URL", "")


def _get_redis():
    global _REDIS, _use_redis
    if _REDIS is None and REDIS_URL:
        try:
            import redis as _redis_mod
            from redis.retry import Retry
            from redis.backoff import NoBackoff
            _REDIS = _redis_mod.from_url(
                REDIS_URL,
                decode_responses=True,
                retry=Retry(NoBackoff(), 0),
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            _REDIS.ping()
            _use_redis = True
            logger.info("Rate limiter using Redis")
        except Exception as e:
            logger.warning("Redis unavailable for rate limiting, falling back to in-memory: %s", e)
            _REDIS = False
            _use_redis = False
    elif _REDIS is None:
        _REDIS = False
    return _REDIS if _use_redis else None


def rate_check(key: str, limit: int = 30, window: int = 60) -> bool:
    ts = time.time()
    redis_conn = _get_redis()
    if redis_conn:
        return _redis_check(redis_conn, key, limit, window)
    return _memory_check(key, limit, window, ts)


def _redis_check(r, key: str, limit: int, window: int) -> bool:
    try:
        pipe = r.pipeline()
        pipe.zremrangebyscore(key, "-inf", time.time() - window)
        pipe.zadd(key, {str(time.time()): time.time()})
        pipe.zcard(key)
        pipe.expire(key, window * 2)
        results = pipe.execute()
        count = results[2] if len(results) > 2 else 0
        return count <= limit
    except Exception as e:
        logger.warning("Redis rate check failed for %s: %s, falling back", key, e)
        return _memory_check(key, limit, window, time.time())


def _memory_check(key: str, limit: int, window: int, ts: float) -> bool:
    bucket = _in_memory_buckets.get(key, [])
    cutoff = ts - window
    bucket = [t for t in bucket if t > cutoff]
    if len(bucket) >= limit:
        _in_memory_buckets[key] = bucket
        return False
    bucket.append(ts)
    _in_memory_buckets[key] = bucket
    return True


def rate_check_ip(ip: str, action: str, limit: int = 30, window: int = 60) -> bool:
    return rate_check(f"ip:{ip}:{action}", limit, window)


def get_login_attempts(identifier: str) -> int:
    redis_conn = _get_redis()
    if redis_conn:
        try:
            val = redis_conn.get(f"login:attempts:{identifier}")
            return int(val) if val else 0
        except Exception:
            pass
    return _in_memory_buckets.get(f"login:attempts:{identifier}", [0])[0] if isinstance(_in_memory_buckets.get(f"login:attempts:{identifier}"), list) else 0


def increment_login_attempts(identifier: str) -> int:
    redis_conn = _get_redis()
    if redis_conn:
        try:
            return int(redis_conn.incr(f"login:attempts:{identifier}"))
        except Exception:
            pass
    key = f"login:attempts:{identifier}"
    if key not in _in_memory_buckets:
        _in_memory_buckets[key] = [0]
    _in_memory_buckets[key][0] += 1
    return _in_memory_buckets[key][0]


def reset_login_attempts(identifier: str):
    redis_conn = _get_redis()
    if redis_conn:
        try:
            redis_conn.delete(f"login:attempts:{identifier}")
            redis_conn.delete(f"login:lock:{identifier}")
            return
        except Exception:
            pass
    _in_memory_buckets.pop(f"login:attempts:{identifier}", None)
    _in_memory_buckets.pop(f"login:lock:{identifier}", None)


def is_login_locked(identifier: str) -> tuple:
    redis_conn = _get_redis()
    if redis_conn:
        try:
            ttl = redis_conn.ttl(f"login:lock:{identifier}")
            if ttl > 0:
                attempts = redis_conn.get(f"login:attempts:{identifier}")
                return True, ttl, int(attempts) if attempts else 0
            return False, 0, 0
        except Exception:
            pass
    lock_until = _in_memory_buckets.get(f"login:lock:{identifier}")
    if lock_until and time.time() < lock_until:
        remaining = int(lock_until - time.time())
        attempts = _in_memory_buckets.get(f"login:attempts:{identifier}", [0])[0]
        return True, remaining, attempts
    return False, 0, 0


def apply_login_lock(identifier: str, attempts: int):
    duration = 0
    if attempts >= 10:
        duration = 3600
    elif attempts >= 5:
        duration = 900
    if duration > 0:
        redis_conn = _get_redis()
        if redis_conn:
            try:
                redis_conn.setex(f"login:lock:{identifier}", duration, "1")
                return
            except Exception:
                pass
        _in_memory_buckets[f"login:lock:{identifier}"] = time.time() + duration
