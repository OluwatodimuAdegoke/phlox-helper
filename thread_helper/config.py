"""Every setting in one place, read from the environment.

The defaults fit a standard Immich install with Docker (the official
docker-compose.yml): change only what differs on your server.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    v = os.environ.get(name, "").strip()
    return int(v) if v else default


def _float(name: str, default: float) -> float:
    v = os.environ.get(name, "").strip()
    return float(v) if v else default


@dataclass(frozen=True)
class Config:
    # Immich's database (the container from Immich's own compose file).
    db_host: str
    db_port: int
    db_name: str
    # The helper's own read-only login.
    db_user: str
    db_password: str | None
    # Immich's server, to check logins.
    immich_url: str
    # Immich's AI service, for naming clusters.
    ml_url: str
    clip_model: str
    # Where the helper keeps built graphs.
    data_dir: Path
    port: int
    check_every_minutes: int
    # Graph shape.
    neighbors: int
    min_similarity: float
    min_cluster: int

    @staticmethod
    def load() -> Config:
        return Config(
            db_host=os.environ.get("DB_HOSTNAME", "immich_postgres"),
            db_port=_int("DB_PORT", 5432),
            db_name=os.environ.get("DB_DATABASE_NAME", "immich"),
            db_user=os.environ.get("HELPER_DB_USER", "thread_helper"),
            db_password=os.environ.get("HELPER_DB_PASSWORD") or None,
            immich_url=os.environ.get("IMMICH_URL", "http://immich_server:2283").rstrip("/"),
            ml_url=os.environ.get("IMMICH_ML_URL", "http://immich_machine_learning:3003").rstrip("/"),
            clip_model=os.environ.get("CLIP_MODEL", "ViT-B-32__openai"),
            data_dir=Path(os.environ.get("DATA_DIR", "/data")),
            port=_int("PORT", 2290),
            check_every_minutes=max(1, _int("CHECK_EVERY_MINUTES", 5)),
            neighbors=max(2, _int("GRAPH_NEIGHBORS", 8)),
            min_similarity=_float("GRAPH_MIN_SIMILARITY", 0.75),
            min_cluster=max(2, _int("GRAPH_MIN_CLUSTER", 3)),
        )

    def password(self) -> str:
        """The helper's database password, which setup.sh puts in .env."""
        if not self.db_password:
            from .db import NotSetUpError

            raise NotSetUpError
        return self.db_password
