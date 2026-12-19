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
    assert "GRANT SELECT ON" in text
    assert "default_transaction_read_only = on" in text
    for t in TABLES:
        assert f'"{t}"' in text
    for bad in ("INSERT", "UPDATE", "DELETE", "SUPERUSER LOGIN", "GRANT ALL"):
        assert bad not in text.replace("NOSUPERUSER", "")
