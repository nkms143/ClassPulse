"""In-memory sliding-window rate limiter for login brute-force protection (VULN-009)."""

from collections import defaultdict, deque
import threading
import time


class LoginRateLimiter:
    """Thread-safe sliding-window rate limiter keyed by client IP and normalized email."""

    def __init__(
        self,
        *,
        window_seconds: int = 60,
        max_failures_per_email: int = 5,
        max_failures_per_ip: int = 30,
    ) -> None:
        self.window_seconds = window_seconds
        self.max_failures_per_email = max_failures_per_email
        self.max_failures_per_ip = max_failures_per_ip
        self._lock = threading.Lock()
        self._email_failures: dict[str, deque[float]] = defaultdict(deque)
        self._ip_failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def is_rate_limited(self, client_ip: str, email: str) -> tuple[bool, int]:
        """Return (limited, retry_after_seconds) if IP or email exceeded failed attempts."""
        now = time.monotonic()
        norm_email = email.strip().lower()
        with self._lock:
            email_bucket = self._email_failures[norm_email]
            ip_bucket = self._ip_failures[client_ip]
            self._prune(email_bucket, now)
            self._prune(ip_bucket, now)

            if len(email_bucket) >= self.max_failures_per_email:
                retry_after = max(1, int(self.window_seconds - (now - email_bucket[0])))
                return True, retry_after
            if len(ip_bucket) >= self.max_failures_per_ip:
                retry_after = max(1, int(self.window_seconds - (now - ip_bucket[0])))
                return True, retry_after
            return False, 0

    def record_failure(self, client_ip: str, email: str) -> None:
        """Record a failed login timestamp for both IP and email."""
        now = time.monotonic()
        norm_email = email.strip().lower()
        with self._lock:
            self._prune(self._email_failures[norm_email], now)
            self._prune(self._ip_failures[client_ip], now)
            self._email_failures[norm_email].append(now)
            self._ip_failures[client_ip].append(now)

    def reset_email(self, email: str) -> None:
        """Clear failed-attempt bucket for an email upon successful login."""
        norm_email = email.strip().lower()
        with self._lock:
            self._email_failures.pop(norm_email, None)

    def clear(self) -> None:
        """Clear all rate-limit tracking state."""
        with self._lock:
            self._email_failures.clear()
            self._ip_failures.clear()


login_rate_limiter = LoginRateLimiter()

