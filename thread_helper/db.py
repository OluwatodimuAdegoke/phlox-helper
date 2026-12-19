"""Reading Immich's database, read-only, with the helper's own login."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np
import psycopg

from . import __version__
from .config import Config

# The columns the helper reads. Checked at start: if a future Immich
# renames them, the helper stops with a clear message instead of
# building a wrong graph.
NEEDED = {
    "asset": {"id", "ownerId", "type", "localDateTime", "fileCreatedAt", "deletedAt", "visibility", "updatedAt"},
    "asset_exif": {"assetId", "city", "country", "latitude", "longitude", "updatedAt"},
    "smart_search": {"assetId", "embedding"},
}


class SchemaChanged(RuntimeError):
    pass


@dataclass
class Library:
    """One person's photos with fingerprints."""

    ids: list[str]
    taken: list[datetime]
    places: list[str | None]
    vectors: np.ndarray  # (n, d) float32
    # Where each was taken, or None.
    coords: list[tuple[float, float] | None] | None = None


def connect(cfg: Config) -> psycopg.Connection:
    conn = psycopg.connect(
        host=cfg.db_host,
        port=cfg.db_port,
        dbname=cfg.db_name,
        user=cfg.db_user,
        password=cfg.password(),
        connect_timeout=15,
        autocommit=True,
    )
    # Belt and braces: the login is read-only already.
    conn.execute("SET default_transaction_read_only = on")
    return conn


def check_schema(conn: psycopg.Connection) -> None:
    rows = conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = ANY(%s)",
        (list(NEEDED),),
    ).fetchall()
    have: dict[str, set[str]] = {}
    for table, column in rows:
        have.setdefault(table, set()).add(column)
    missing = [f"{t}.{c}" for t, cols in NEEDED.items() for c in sorted(cols - have.get(t, set()))]
    if missing:
        raise SchemaChanged(
            "Immich's database doesn't look the way this helper expects (missing "
            + ", ".join(missing)
            + "). Update the helper, or tell the project which Immich version you run."
        )


_WHERE = """
    a."ownerId" = %(owner)s
    AND a."deletedAt" IS NULL
    AND a.visibility = 'timeline'
    AND a.type IN ('IMAGE', 'VIDEO')
"""


def signature(conn: psycopg.Connection, owner: str) -> str:
    """Changes whenever photos, their places or fingerprints change: cheap
    to read."""
    # _WHERE is a constant; the owner is a parameter.
    n, last, place = conn.execute(  # noqa: S608
        f"""SELECT count(*), max(a."updatedAt"), max(e."updatedAt") FROM asset a
            JOIN smart_search s ON s."assetId" = a.id
            LEFT JOIN asset_exif e ON e."assetId" = a.id WHERE {_WHERE}""",
        {"owner": owner},
    ).fetchone()
    stamp = "|".join(t.isoformat() if t else "-" for t in (last, place))
    # The helper's version too: a new version builds every graph once.
    return f"{n}:{stamp}:v{__version__}"


def library(conn: psycopg.Connection, owner: str) -> Library:
    ids: list[str] = []
    taken: list[datetime] = []
    places: list[str | None] = []
    vectors: list[np.ndarray] = []
    coords: list[tuple[float, float] | None] = []
    with conn.cursor() as cur:
        cur.execute(  # noqa: S608 - _WHERE is a constant
            f"""SELECT a.id::text, coalesce(a."localDateTime", a."fileCreatedAt"), e.city, e.country,
                       e.latitude, e.longitude, s.embedding::real[]
                FROM asset a
                JOIN smart_search s ON s."assetId" = a.id
                LEFT JOIN asset_exif e ON e."assetId" = a.id
                WHERE {_WHERE}
                ORDER BY 2""",
            {"owner": owner},
        )
        for id_, when, city, country, lat, lon, vec in cur:
            coords.append((lat, lon) if lat is not None and lon is not None else None)
            ids.append(id_)
            taken.append(when)
            places.append(", ".join(p for p in (city, country) if p) or None)
            vectors.append(np.asarray(vec, dtype=np.float32))
    v = np.vstack(vectors) if vectors else np.zeros((0, 512), dtype=np.float32)
    return Library(ids=ids, taken=taken, places=places, vectors=v, coords=coords)
