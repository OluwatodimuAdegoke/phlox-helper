"""The SQL that gives the helper its read-only database login, printed for
setup.sh, which runs it inside Immich's database container.

thread-helper-sql prints it, with the password from HELPER_DB_PASSWORD.
"""

from __future__ import annotations

import os
import sys

from psycopg import sql

from .config import Config
from .db import NEEDED

# What the helper may read: these columns of these tables, nothing else,
# and nothing may be written.
TABLES = tuple(NEEDED)


def statements(user: str, password: str, database: str) -> list[sql.Composed]:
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
        # Anything granted before goes; only the columns it reads come back.
        sql.SQL("REVOKE ALL ON {tables} FROM {u}").format(tables=sql.SQL(", ").join(sql.Identifier(t) for t in TABLES), u=u),
        *(
            sql.SQL("GRANT SELECT ({cols}) ON {t} TO {u}").format(
                cols=sql.SQL(", ").join(sql.Identifier(c) for c in sorted(NEEDED[t])), t=sql.Identifier(t), u=u
            )
            for t in TABLES
        ),
    ]


def script(user: str, password: str, database: str) -> str:
    """All of it, as one transaction: it works whole or not at all."""
    body = ";\n".join(s.as_string(None) for s in statements(user, password, database))
    return f"BEGIN;\n{body};\nCOMMIT;\n"


def main() -> None:
    password = os.environ.get("HELPER_DB_PASSWORD", "")
    if not password:
        sys.exit("thread-helper-sql: set HELPER_DB_PASSWORD")
    cfg = Config.load()
    sys.stdout.write(script(cfg.db_user, password, cfg.db_name))


if __name__ == "__main__":
    main()
