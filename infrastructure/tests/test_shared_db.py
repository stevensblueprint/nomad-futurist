"""Offline tests for the shared PostgreSQL connection helper."""

import importlib
from pathlib import Path
import sys
from unittest.mock import Mock

import psycopg
from psycopg.pq import ConnStatus
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def db(monkeypatch):
    module = importlib.import_module("functions.shared.db")
    monkeypatch.setattr(module, "_connection", None)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key, value in {
        "DB_HOST": "db.example.test", "DB_PORT": "5432", "DB_NAME": "postgres",
        "DB_USER": "nomad_app", "AWS_REGION": "us-east-1",
    }.items():
        monkeypatch.setenv(key, value)
    client = Mock()
    client.generate_db_auth_token.side_effect = ["iam-token-1", "iam-token-2", "iam-token-3"]
    monkeypatch.setattr(module.boto3, "client", Mock(return_value=client))
    return module


def connection():
    conn = Mock(closed=False)
    conn.info.status = ConnStatus.OK
    return conn


def test_iam_token_is_the_password_and_connection_is_cached(db, monkeypatch):
    conn = connection()
    connect = Mock(return_value=conn)
    monkeypatch.setattr(db.psycopg, "connect", connect)
    assert db.get_connection() is conn
    assert db.get_connection() is conn
    db.boto3.client.assert_called_once_with("rds", region_name="us-east-1")
    db.boto3.client.return_value.generate_db_auth_token.assert_called_once_with(
        DBHostname="db.example.test", Port=5432, DBUsername="nomad_app", Region="us-east-1",
    )
    connect.assert_called_once_with(
        host="db.example.test", port=5432, dbname="postgres", user="nomad_app",
        password="iam-token-1", connect_timeout=5, sslmode="verify-full",
        sslrootcert=str(db.CA_BUNDLE), options="-c statement_timeout=5000",
        autocommit=False,
    )
    assert db.CA_BUNDLE.read_bytes() == (
        Path(__file__).resolve().parents[1] / "functions/db_migrator/rds-global-bundle.crt"
    ).read_bytes()


@pytest.mark.parametrize("state", ["closed", "broken"])
def test_unusable_connection_reconnects_once_with_a_fresh_token(db, monkeypatch, state):
    old, new = connection(), connection()
    connect = Mock(side_effect=[old, new])
    monkeypatch.setattr(db.psycopg, "connect", connect)
    assert db.get_connection() is old
    if state == "closed":
        old.closed = True
    else:
        old.info.status = ConnStatus.BAD
    assert db.get_connection() is new
    assert connect.call_count == 2
    assert [c.kwargs["password"] for c in connect.call_args_list] == ["iam-token-1", "iam-token-2"]


def test_database_url_skips_iam_and_tls(db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://local/test")
    conn = connection()
    connect = Mock(return_value=conn)
    monkeypatch.setattr(db.psycopg, "connect", connect)
    assert db.get_connection() is conn
    db.boto3.client.assert_not_called()
    connect.assert_called_once_with(
        "postgresql://local/test", connect_timeout=5,
        options="-c statement_timeout=5000", autocommit=False, sslmode="disable",
    )


@pytest.mark.parametrize("stage", ["token", "connect"])
def test_failures_do_not_expose_token_in_exceptions_or_logs(db, monkeypatch, caplog, stage):
    import traceback

    error = psycopg.OperationalError("iam-token-1 token-value SELECT sensitive_sql")
    if stage == "token":
        db.boto3.client.return_value.generate_db_auth_token.side_effect = error
    else:
        monkeypatch.setattr(db.psycopg, "connect", Mock(side_effect=error))
    with pytest.raises(db.DatabaseUnavailable) as caught:
        db.get_connection()
    text = "".join(traceback.format_exception(caught.value)) + caplog.text
    for value in ("iam-token-1", "token-value", "SELECT sensitive_sql"):
        assert value not in text


def test_transaction_commits_on_success_and_rolls_back_on_failure(db):
    from contextlib import contextmanager

    calls = []

    @contextmanager
    def native_transaction():
        calls.append("begin")
        try:
            yield
        except Exception:
            calls.append("rollback")
            raise
        else:
            calls.append("commit")

    conn = Mock()
    conn.transaction = native_transaction
    with db.transaction(conn) as active:
        assert active is conn
    with pytest.raises(ValueError, match="stop"):
        with db.transaction(conn):
            raise ValueError("stop")
    assert calls == ["begin", "commit", "begin", "rollback"]


@pytest.mark.parametrize("error", [psycopg.OperationalError, psycopg.errors.QueryCanceled])
def test_transaction_maps_connection_and_statement_timeouts(db, error):
    from contextlib import contextmanager

    @contextmanager
    def native_transaction():
        yield

    conn = Mock()
    conn.transaction = native_transaction
    with pytest.raises(db.DatabaseUnavailable, match="Database is unavailable"):
        with db.transaction(conn):
            raise error("sensitive SQL")
