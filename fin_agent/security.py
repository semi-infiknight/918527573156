"""Prod-hardening helpers: timing-safe key checks and rate limiting."""
import hashlib
import hmac
import threading
import time
from collections import defaultdict, deque


def key_matches(provided, expected):
    """Constant-time comparison; both sides are hashed first so length
    differences don't leak timing."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(_sha(provided), _sha(expected))


def _sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


class RateLimiter:
    """Simple sliding-window limiter, per API key. Thread-safe."""

    def __init__(self, max_requests=60, window_seconds=60):
        self.max_requests = max_requests
        self.window = window_seconds
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.max_requests:
                return False
            q.append(now)
            return True

    def retry_after(self, key):
        with self._lock:
            q = self._hits.get(key)
            if not q:
                return 0
            return max(0, int(self.window - (time.monotonic() - q[0])) + 1)
