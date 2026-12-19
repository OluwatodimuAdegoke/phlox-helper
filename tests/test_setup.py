from thread_helper.setup import TABLES, parse_env, statements


def test_reads_immich_env_files():
    env = parse_env(
        """
# comment
UPLOAD_LOCATION=./library
DB_PASSWORD="quoted pass"
DB_USERNAME=postgres  # trailing comment
export DB_DATABASE_NAME='immich'
NOEQUALS
"""
    )
    assert env == {"UPLOAD_LOCATION": "./library", "DB_PASSWORD": "quoted pass", "DB_USERNAME": "postgres", "DB_DATABASE_NAME": "immich"}


def test_only_read_access_is_granted():
    text = " ".join(s.as_string(None) for s in statements("thread_helper", "pw", "immich"))
    assert "GRANT SELECT (" in text, "only some columns"
    assert "REVOKE ALL ON" in text, "whole-table access from older versions goes"
    assert '"embedding"' in text and '"originalPath"' not in text
    assert "default_transaction_read_only = on" in text
    for t in TABLES:
        assert f'"{t}"' in text
    for bad in ("INSERT", "UPDATE", "DELETE", "SUPERUSER LOGIN", "GRANT ALL"):
        assert bad not in text.replace("NOSUPERUSER", "")


def test_setup_sleeps_until_stopped(tmp_path, monkeypatch):
    import os
    import signal
    import subprocess
    import sys
    import time

    env = {**os.environ, "AUTO_SETUP": "false"}
    p = subprocess.Popen([sys.executable, "-m", "thread_helper.setup"], env=env, stdout=subprocess.PIPE, text=True)
    time.sleep(1.5)
    assert p.poll() is None, "still running after its job"
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=5) == 0
    assert "sleeping until the stack stops" in p.stdout.read()
