import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from thread_helper import db
from thread_helper.setup import TABLES, script

ROOT = Path(__file__).resolve().parent.parent


def test_only_some_columns_and_no_writing():
    text = script("thread_helper", "pw", "immich")
    assert text.startswith("BEGIN;") and text.rstrip().endswith("COMMIT;"), "whole or not at all"
    assert "GRANT SELECT (" in text, "only some columns"
    assert "REVOKE ALL ON" in text, "anything granted before goes"
    assert "default_transaction_read_only = on" in text
    assert '"embedding"' in text and '"originalPath"' not in text
    for t in TABLES:
        assert f'"{t}"' in text
    for bad in ("INSERT", "UPDATE", "DELETE", "SUPERUSER LOGIN", "GRANT ALL"):
        assert bad not in text.replace("NOSUPERUSER", "")


def test_odd_passwords_are_quoted():
    assert "PASSWORD 'it''s; DROP ROLE x'" in script("thread_helper", "it's; DROP ROLE x", "immich")


def test_sql_needs_a_password():
    env = {k: v for k, v in os.environ.items() if k != "HELPER_DB_PASSWORD"}
    r = subprocess.run([sys.executable, "-m", "thread_helper.setup"], env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "HELPER_DB_PASSWORD" in r.stderr


class FakeConn:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, *_):
        return self

    def fetchall(self):
        return self.rows


def catalog(readable=True, drop=None):
    return [(t, c, readable or c != "updatedAt") for t, cols in db.NEEDED.items() for c in cols if (t, c) != drop]


def test_schema_check_tells_a_missing_grant_from_a_changed_immich():
    db.check_schema(FakeConn(catalog()))
    with pytest.raises(db.NotSetUpError, match=r"run setup\.sh again"):
        db.check_schema(FakeConn(catalog(readable=False)))
    with pytest.raises(db.SchemaChanged):
        db.check_schema(FakeConn(catalog(drop=("asset", "updatedAt"))))


def test_no_password_says_run_setup(monkeypatch):
    from thread_helper.config import Config

    monkeypatch.delenv("HELPER_DB_PASSWORD", raising=False)
    with pytest.raises(db.NotSetUpError, match=r"run setup\.sh"):
        Config.load().password()


@pytest.fixture
def stack(tmp_path):
    """A helper folder, with a fake docker that records what it's asked."""
    folder = tmp_path / "thread-helper"
    folder.mkdir()
    for f in ("setup.sh", "compose.yaml", ".env.example"):
        (folder / f).write_text((ROOT / f).read_text())
    immich = tmp_path / "immich"
    immich.mkdir()
    (immich / ".env").write_text("DB_PASSWORD=secret-admin\nDB_USERNAME=pg\nDB_DATABASE_NAME=photos\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "docker.log"
    (bin_ / "docker").write_text(
        f"""#!/bin/sh
echo "$*" >> {log}
case "$1" in
  inspect) exit 0 ;;
  compose) echo "SQL for $HELPER_DB_PASSWORD in $DB_DATABASE_NAME" ;;
  exec) cat >> {log} ;;
esac
"""
    )
    (bin_ / "docker").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    (folder / ".env.example").write_text((ROOT / ".env.example").read_text().replace("/opt/stacks/immich", str(immich)))

    def run(*args):
        return subprocess.run(["sh", str(folder / "setup.sh"), *args], env=env, capture_output=True, text=True)

    return folder, log, run


def test_setup_script(stack):
    folder, log, run = stack
    r = run()
    assert r.returncode == 0, r.stderr
    env = (folder / ".env").read_text()
    password = next(line.split("=", 1)[1] for line in env.splitlines() if line.startswith("HELPER_DB_PASSWORD="))
    assert len(password) >= 32
    assert "DB_DATABASE_NAME=photos" in env, "the helper learns Immich's database name"
    assert stat.S_IMODE((folder / ".env").stat().st_mode) == 0o600
    calls = log.read_text()
    assert "exec -i immich_postgres psql -v ON_ERROR_STOP=1 -q -U pg -d photos" in calls
    assert f"SQL for {password} in photos" in calls, "the SQL went to Immich's database"
    assert "secret-admin" not in calls and password not in calls.split("SQL for")[0], "no passwords on command lines"

    # Again: same password, grants refreshed.
    assert run().returncode == 0
    assert (folder / ".env").read_text().count("HELPER_DB_PASSWORD=") == 1
    assert f"HELPER_DB_PASSWORD={password}" in (folder / ".env").read_text()


def test_setup_print_runs_nothing(stack):
    folder, log, run = stack
    r = run("--print")
    assert r.returncode == 0 and "choose-a-long-password" in r.stdout
    assert "exec" not in log.read_text() and not (folder / ".env").exists()
