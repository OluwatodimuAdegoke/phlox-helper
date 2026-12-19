"""Who's asking: checked with Immich itself, so only people with an
Immich login on this server can use the helper, and each sees only their
own photos."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass

import httpx


@dataclass
class User:
    id: str


class NotSignedInError(Exception):
    pass


class Immich:
    """Checks login tokens with Immich. Answers are kept briefly, by a hash
    of the token (never the token itself): a valid login for a minute, a
    refused one for 30 seconds, so bad tokens can't be used to hammer
    Immich through the helper."""

    def __init__(self, url: str, client: httpx.Client | None = None, cache_seconds: int = 60, refused_seconds: int = 30):
        self.url = url
        self.client = client or httpx.Client(timeout=10, follow_redirects=False)
        self.cache_seconds = cache_seconds
        self.refused_seconds = refused_seconds
        self._seen: dict[str, tuple[User | None, float]] = {}

    def user(self, token: str | None) -> User:
        if not token:
            raise NotSignedInError
        key = hashlib.sha256(token.encode()).hexdigest()
        hit = self._seen.get(key)
        if hit and hit[1] > time.monotonic():
            if hit[0] is None:
                raise NotSignedInError
            return hit[0]
        try:
            r = self.client.get(f"{self.url}/api/users/me", headers={"authorization": f"Bearer {token}"})
        except httpx.HTTPError as e:
            raise ConnectionError(f"can't reach Immich at {self.url}") from e
        if len(self._seen) > 1000:
            self._seen.clear()
        if r.status_code in (401, 403):
            self._seen[key] = (None, time.monotonic() + self.refused_seconds)
            raise NotSignedInError
        r.raise_for_status()
        u = User(id=str(r.json()["id"]))
        self._seen[key] = (u, time.monotonic() + self.cache_seconds)
        return u
