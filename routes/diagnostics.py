"""One privacy-safe event per request and fresh diagnostics even on cache hits."""
import json
import logging
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps
from threading import Lock
from time import perf_counter
from traceback import walk_tb
from uuid import uuid4

from django.http import JsonResponse

logger = logging.getLogger('routes.requests')
_current = ContextVar('route_metrics', default=None)


class RequestMetrics:
    def __init__(self):
        self.started = perf_counter()
        self.request_id = uuid4().hex
        self.calls = {'osrm': 0, 'census': 0}
        self.lock = Lock()
        self.timings = {}
        self.route_cache = 'none'
        self.response_cache = 'none'
        self.stage = 'validate'
        self.failure = {}

    def elapsed(self, stage, start):
        self.timings[stage] = round((perf_counter() - start) * 1000, 3)

    def finish(self, response):
        self.elapsed('total', self.started)
        response['X-Request-ID'] = self.request_id
        response['X-Provider-Calls'] = str(sum(self.calls.values()))
        response['X-Route-Cache'] = self.route_cache
        response['Server-Timing'] = ', '.join(
            f'{name};dur={ms}' for name, ms in self.timings.items())
        status = response.status_code
        level = logging.INFO
        if status >= 500:
            level = logging.ERROR if status == 500 else logging.WARNING
        if logger.isEnabledFor(level):
            if status >= 400:
                self.failure['stage'] = self.stage
            if 'Retry-After' in response:
                self.failure['retry_after_seconds'] = int(response['Retry-After'])
            event = {
                'timestamp': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                'event': 'route_request', 'level': logging.getLevelName(level),
                'request_id': self.request_id, 'status': status,
                'code': getattr(response, 'error_code', 'ok'),
                'calls': self.calls, 'route_cache': self.route_cache,
                'response_cache': self.response_cache, 'timing_ms': self.timings,
                **self.failure,
            }
            logger.log(level, json.dumps(event, separators=(',', ':')))


def count_call(provider):
    """Count actual outbound attempts, including those on the Census helper."""
    metrics = _current.get()
    if metrics is not None:
        with metrics.lock:
            metrics.calls[provider] += 1


def error_response(code, message, status, **extra):
    response = JsonResponse({'code': code, 'error': message, **extra}, status=status)
    response.error_code = code
    return response


def observed(view):
    @wraps(view)
    def wrapper(request):
        metrics = RequestMetrics()
        token = _current.set(metrics)
        try:
            try:
                response = view(request, metrics)
            except Exception as exc:
                # A traceback message can contain a full geocoder URL. Record
                # code locations without exception text, source lines or locals.
                metrics.failure = {
                    'exception': type(exc).__name__,
                    'frames': [f"{frame.f_globals.get('__name__')}.{frame.f_code.co_name}:{line}"
                               for frame, line in walk_tb(exc.__traceback__)][-10:],
                }
                response = error_response('internal_error', 'Unable to process this trip.', 500)
            metrics.finish(response)
            return response
        finally:
            _current.reset(token)
    return wrapper
