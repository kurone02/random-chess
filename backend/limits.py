"""Limits on repeated attempts. Kept in memory, so they start over with the server."""

from __future__ import annotations

import math
import threading
import time
from collections import deque

from fastapi import HTTPException


class Limiter:
    """Allows `most` attempts per key within any `seconds`."""

    def __init__(self, most: int, seconds: float) -> None:
        self.most = most
        self.seconds = seconds
        self.attempts: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def take(self, key: str) -> None:
        """Count an attempt, or refuse it with a 429 if there were too many."""
        now = time.monotonic()
        with self.lock:
            if len(self.attempts) > 10_000:
                self.attempts = {k: a for k, a in self.attempts.items() if a and a[-1] > now - self.seconds}
            recent = self.attempts.setdefault(key, deque())
            while recent and recent[0] <= now - self.seconds:
                recent.popleft()
            if len(recent) >= self.most:
                wait = recent[0] + self.seconds - now
                minutes = math.ceil(wait / 60)
                raise HTTPException(
                    429,
                    f"Too many attempts. Try again in {minutes} {'minute' if minutes == 1 else 'minutes'}.",
                    headers={"Retry-After": str(math.ceil(wait))},
                )
            recent.append(now)

    def give_back(self, key: str) -> None:
        """Forget the latest attempt, because it turned out to be fine."""
        with self.lock:
            if self.attempts.get(key):
                self.attempts[key].pop()

    def clear(self) -> None:
        with self.lock:
            self.attempts.clear()


# Only failed sign-ins count. The limit per account is higher than the one per address,
# so that a stranger cannot easily lock someone out.
sign_ins_by_address = Limiter(20, 15 * 60)
sign_ins_by_account = Limiter(100, 15 * 60)
sign_ups_by_address = Limiter(10, 60 * 60)
ALL = (sign_ins_by_address, sign_ins_by_account, sign_ups_by_address)
