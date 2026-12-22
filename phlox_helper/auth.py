"""Who's asking: checked with Immich itself, so only people with an
Immich login on this server can use the helper, and each sees only their
own photos."""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass

import httpx


@dataclass
class User:
    id: str


class NotSignedInError(Exception):
    pass


class TooManyError(Exception):
    """Too many logins to check from one place: someone trying tokens."""


MAX_SEEN = 1000


class Immich:
    """Checks login tokens with Immich. Answers are kept briefly, by a hash
    of the token (never the token itself): a valid login for 20 seconds (so
    a signed-out login stops working soon after), a refused one for 30, so
    bad tokens can't be used to hammer Immich through the helper. Each
    address may have Immich check only so many new tokens a minute."""

    def __init__(self, url: str, client: httpx.Client | None = None, cache_seconds: int = 20, refused_seconds: int = 30, checks_per_minute: int = 30):
        self.url = url
        self.client = client or httpx.Client(timeout=10, follow_redirects=False)
        self.cache_seconds = cache_seconds
        self.refused_seconds = refused_seconds
        self.checks_per_minute = checks_per_minute
        self._seen: dict[str, tuple[User | None, float]] = {}
        self._checks: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _remember(self, key: str, user: User | None, seconds: int) -> None:
        now = time.monotonic()
        with self._lock:
            self._seen.pop(key, None)
            self._seen[key] = (user, now + seconds)
            if len(self._seen) > MAX_SEEN:
                # Expired ones go first, then the oldest: a flood of bad
                # tokens can't push out everything at once.
                for k in [k for k, (_, until) in self._seen.items() if until <= now]:
                    del self._seen[k]
                while len(self._seen) > MAX_SEEN:
                    del self._seen[next(iter(self._seen))]

    def _may_check(self, place: str) -> bool:
        now = time.monotonic()
        with self._lock:
            recent = [t for t in self._checks.get(place, ()) if t > now - 60]
            if len(recent) >= self.checks_per_minute:
                self._checks[place] = recent
                return False
            recent.append(now)
            self._checks[place] = recent
            if len(self._checks) > MAX_SEEN:
                for k in [k for k, ts in self._checks.items() if not ts or ts[-1] <= now - 60]:
                    del self._checks[k]
                while len(self._checks) > MAX_SEEN:
                    del self._checks[next(iter(self._checks))]
            return True

    def user(self, token: str | None, place: str = "") -> User:
        if not token:
            raise NotSignedInError
        key = hashlib.sha256(token.encode()).hexdigest()
        hit = self._seen.get(key)
        if hit and hit[1] > time.monotonic():
            if hit[0] is None:
                raise NotSignedInError
            return hit[0]
        if not self._may_check(place):
            raise TooManyError
        try:
            r = self.client.get(f"{self.url}/api/users/me", headers={"authorization": f"Bearer {token}"})
        except httpx.HTTPError as e:
            raise ConnectionError(f"can't reach Immich at {self.url}") from e
        if r.status_code in (401, 403):
            self._remember(key, None, self.refused_seconds)
            raise NotSignedInError
        try:
            if r.status_code != 200:
                raise ValueError(f"status {r.status_code}")
            u = User(id=str(r.json()["id"]))
        except (ValueError, KeyError, TypeError) as e:
            # Immich failing (a 5xx, an odd answer) isn't the login's fault.
            raise ConnectionError(f"Immich at {self.url} answered oddly: {e}") from e
        self._remember(key, u, self.cache_seconds)
        return u
