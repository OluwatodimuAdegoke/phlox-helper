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


class NotSetUpError(RuntimeError):
    """The helper's login is missing, or may not read what it needs."""

    def __init__(self, again: bool = False):
        super().__init__(
            "this helper version reads a little more of Immich's database: run setup.sh again in the helper's folder, then restart it"
            if again
            else "the helper's database login isn't set up: run setup.sh in the helper's folder (see the README), then restart it"
        )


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
    try:
        conn = psycopg.connect(
            host=cfg.db_host,
            port=cfg.db_port,
            dbname=cfg.db_name,
            user=cfg.db_user,
            password=cfg.password(),
            connect_timeout=15,
            autocommit=True,
        )
    except psycopg.OperationalError as e:
        text = str(e)
        if "password authentication failed" in text or ("does not exist" in text and f'"{cfg.db_user}"' in text):
            raise NotSetUpError from e
        raise
    # Belt and braces: the login is read-only already.
    conn.execute("SET default_transaction_read_only = on")
    return conn


def check_schema(conn: psycopg.Connection) -> None:
    # The catalog lists every column, readable or not (information_schema
    # would hide the ones the login may not read).
    rows = conn.execute(
        """SELECT c.relname, a.attname, has_column_privilege(c.oid, a.attnum, 'SELECT')
             FROM pg_attribute a
             JOIN pg_class c ON c.oid = a.attrelid
             JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema() AND c.relname = ANY(%s)
              AND a.attnum > 0 AND NOT a.attisdropped""",
        (list(NEEDED),),
    ).fetchall()
    have: dict[str, set[str]] = {}
    readable: dict[str, set[str]] = {}
    for table, column, ok in rows:
        have.setdefault(table, set()).add(column)
        if ok:
            readable.setdefault(table, set()).add(column)
    missing = [f"{t}.{c}" for t, cols in NEEDED.items() for c in sorted(cols - have.get(t, set()))]
    if not missing and any(cols - readable.get(t, set()) for t, cols in NEEDED.items()):
        raise NotSetUpError(again=True)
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
