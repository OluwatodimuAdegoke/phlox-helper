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
    email: str
    is_admin: bool


class NotSignedIn(Exception):
    pass


class Immich:
    def __init__(self, url: str, client: httpx.Client | None = None, cache_seconds: int = 300):
        self.url = url
        self.client = client or httpx.Client(timeout=10, follow_redirects=False)
        self.cache_seconds = cache_seconds
        # By a hash of the token, never the token itself.
        self._seen: dict[str, tuple[User, float]] = {}

    def _headers(self, token: str | None, api_key: str | None) -> dict[str, str]:
        if api_key:
            return {"x-api-key": api_key}
        if token:
            return {"authorization": f"Bearer {token}"}
        raise NotSignedIn()

    def user(self, token: str | None = None, api_key: str | None = None) -> User:
        headers = self._headers(token, api_key)
        key = hashlib.sha256((token or "") .encode() + b"|" + (api_key or "").encode()).hexdigest()
        hit = self._seen.get(key)
        if hit and hit[1] > time.monotonic():
            return hit[0]
        try:
            r = self.client.get(f"{self.url}/api/users/me", headers=headers)
        except httpx.HTTPError as e:
            raise ConnectionError(f"can't reach Immich at {self.url}") from e
        if r.status_code in (401, 403):
            self._seen.pop(key, None)
            raise NotSignedIn()
        r.raise_for_status()
        j = r.json()
        u = User(id=j["id"], email=j.get("email", ""), is_admin=bool(j.get("isAdmin")))
        if len(self._seen) > 1000:
            self._seen.clear()
        self._seen[key] = (u, time.monotonic() + self.cache_seconds)
        return u

    def sign_in(self, email: str, password: str) -> str | None:
        """A login session for the status page, or None if refused."""
        try:
            r = self.client.post(
                f"{self.url}/api/auth/login",
                json={"email": email, "password": password},
                headers={"deviceModel": "Thread helper", "deviceType": "Web"},
            )
        except httpx.HTTPError as e:
            raise ConnectionError(f"can't reach Immich at {self.url}") from e
        if r.status_code in (400, 401):
            return None
        r.raise_for_status()
        return r.json().get("accessToken")

    def sign_out(self, token: str) -> None:
        try:
            self.client.post(f"{self.url}/api/auth/logout", headers={"authorization": f"Bearer {token}"})
        except httpx.HTTPError:
            pass
        self._seen.clear()
