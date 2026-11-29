"""Tiny fixed-window rate limiter backed by Django's cache (no extra dependencies)."""
import math
import time
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render


def client_ip(request):
    """Client IP. X-Forwarded-For is only trusted when a proxy we control is in front."""
    if settings.TRUST_PROXY_HEADERS:
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if forwarded:
            # the last entry is the one appended by our own proxy; earlier ones can be spoofed
            return forwarded.split(',')[-1].strip()
    return request.META.get('REMOTE_ADDR', 'unknown')


def rate_limit(scope, limit, window, methods=('POST',)):
    """Allow `limit` requests per `window` seconds per client IP; answer 429 beyond that."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if settings.RATELIMIT_ENABLED and request.method in methods:
                key = f'rl:{scope}:{client_ip(request)}'
                now = time.time()
                count, reset_at = cache.get(key) or (0, now + window)
                count += 1
                cache.set(key, (count, reset_at), max(1, math.ceil(reset_at - now)))
                if count > limit:
                    return render(request, '429.html', status=429)
            return view(request, *args, **kwargs)
        return wrapper
    return decorator
