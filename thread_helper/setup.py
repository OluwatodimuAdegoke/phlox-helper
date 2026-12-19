"""The setup step: runs each time the stack starts, then sleeps until it
stops (so Dockge shows the stack as running; it does nothing meanwhile).

It alone reads Immich's .env (mounted read-only), to make sure the
helper's read-only database login exists, gives it a fresh random
password, and leaves that password for the helper in a shared volume.
The helper itself never sees Immich's admin password.

With AUTO_SETUP=false it does nothing: see the README's manual setup.
"""

from __future__ import annotations

import os
import secrets
import signal
import sys
import threading
from pathlib import Path

import psycopg
from psycopg import sql

from .config import Config

from .db import NEEDED

# What the helper may read: these columns of these tables, nothing else,
# and nothing may be written.
TABLES = tuple(NEEDED)


def parse_env(text: str) -> dict[str, str]:
    """Reads a docker-style .env file: KEY=value lines, # comments,
    optional quotes."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        out[key] = value
    return out


def statements(user: str, password: str, database: str) -> list[sql.Composed]:
    """The SQL the setup runs (the README's manual setup is the same)."""
    u = sql.Identifier(user)
    return [
        sql.SQL(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = {name}) "
            "THEN CREATE ROLE {u} LOGIN; END IF; END $$"
        ).format(name=sql.Literal(user), u=u),
        sql.SQL("ALTER ROLE {u} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {p}").format(u=u, p=sql.Literal(password)),
        sql.SQL("ALTER ROLE {u} SET default_transaction_read_only = on").format(u=u),
        sql.SQL("GRANT CONNECT ON DATABASE {d} TO {u}").format(d=sql.Identifier(database), u=u),
        sql.SQL("GRANT USAGE ON SCHEMA public TO {u}").format(u=u),
        # Whole-table access from older versions goes; only the columns it
        # reads come back.
        sql.SQL("REVOKE ALL ON {tables} FROM {u}").format(tables=sql.SQL(", ").join(sql.Identifier(t) for t in TABLES), u=u),
        *(
            sql.SQL("GRANT SELECT ({cols}) ON {t} TO {u}").format(
                cols=sql.SQL(", ").join(sql.Identifier(c) for c in sorted(NEEDED[t])), t=sql.Identifier(t), u=u
            )
            for t in TABLES
        ),
    ]


def run(cfg: Config) -> int:
    if not cfg.auto_setup:
        print("setup: AUTO_SETUP is off; using the password you set (manual setup)")
        return 0
    try:
        env = parse_env(cfg.immich_env_file.read_text())
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        print(
            f"setup: can't read Immich's .env at {cfg.immich_env_file}. "
            "Set IMMICH_DIR in the helper's .env to the folder with Immich's docker-compose.yml and .env.",
            file=sys.stderr,
        )
        return 1
    admin = env.get("DB_USERNAME", "postgres")
    admin_password = env.get("DB_PASSWORD")
    database = env.get("DB_DATABASE_NAME", cfg.db_name)
    if not admin_password:
        print("setup: Immich's .env has no DB_PASSWORD", file=sys.stderr)
        return 1

    password = secrets.token_urlsafe(32)
    try:
        with psycopg.connect(host=cfg.db_host, port=cfg.db_port, dbname=database, user=admin, password=admin_password, connect_timeout=15, autocommit=True) as conn:
            for s in statements(cfg.db_user, password, database):
                conn.execute(s)
    except psycopg.OperationalError as e:
        print(f"setup: can't reach Immich's database at {cfg.db_host}:{cfg.db_port}: {e}", file=sys.stderr)
        return 1

    path = cfg.db_password_file
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(password)
    os.replace(tmp, path)
    print(f"setup: read-only login '{cfg.db_user}' ready (reads {', '.join(TABLES)})")
    return 0


READY = Path("/tmp/setup-ready")


def stay() -> None:
    """Sleeps until the stack stops, so Dockge shows the stack as running.
    It does nothing meanwhile: no network, no work."""
    stop = threading.Event()
    # As the container's first process, SIGTERM is ignored unless handled.
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    print("setup: done; sleeping until the stack stops")
    stop.wait()


def main() -> None:
    # Left from an earlier run of this container: not ready until this run is.
    READY.unlink(missing_ok=True)
    code = run(Config.load())
    if code != 0:
        sys.exit(code)
    # The healthcheck: the helper starts once setup has done its job.
    READY.touch()
    if os.environ.get("STAY_AFTER_SETUP", "true").strip().lower() not in ("0", "false", "no", "off"):
        stay()


if __name__ == "__main__":
    main()
