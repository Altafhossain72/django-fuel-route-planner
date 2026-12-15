"""Coalesce identical cache misses within a worker. Only successful loads persist."""
from concurrent.futures import Future
from threading import Lock

from django.core.cache import cache

_pending = {}
_lock = Lock()


def cached(key, seconds, load):
    """Return (read-only value, source). Never hold the lock during I/O or waits."""
    value = cache.get(key)
    if value is not None:
        return value, 'hit'

    with _lock:
        flight = _pending.get(key)
        leader = flight is None
        if leader:
            flight = _pending[key] = Future()
    if not leader:
        return flight.result(), 'shared'

    try:
        # A previous leader may have finished between our cache read and lock.
        value = cache.get(key)
        source = 'hit'
        if value is None:
            value = load()
            cache.set(key, value, seconds)
            source = 'miss'
        flight.set_result(value)
        return value, source
    except BaseException as exc:
        flight.set_exception(exc)
        raise
    finally:
        with _lock:
            del _pending[key]
