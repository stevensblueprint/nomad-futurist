"""Reuse one PostgreSQL connection per Lambda container.

The password is a short-lived IAM token held only in memory. Connection and service errors are replaced with a
fixed message so driver diagnostics cannot disclose credentials or SQL.
"""

from contextlib import contextmanager
import os
from pathlib import Path

import psycopg
from psycopg.pq import ConnStatus

try:
    import boto3
except ImportError:  # pragma: no cover
    # The Lambda runtime always provides boto3. Local runs that use DATABASE_URL
    # (for example the backend integration tests) do not need it.
    boto3 = None


CA_BUNDLE = Path(__file__).resolve().parent / "rds-global-bundle.crt"
_connection = None


class DatabaseUnavailable(Exception):
    """The database connection or a database operation is unavailable."""


def get_connection():
    """Return a usable cached connection, or open one with bounded timeouts."""
    global _connection

    if _connection is not None:
        if not _connection.closed and _connection.info.status != ConnStatus.BAD:
            return _connection
        # Close a broken socket before replacing it. Do not retry SQL writes.
        try:
            _connection.close()
        except Exception:
            pass
        _connection = None

    try:
        options = {
            "connect_timeout": 5,
            "options": "-c statement_timeout=5000",
            "autocommit": False,
        }
        database_url = os.environ.get("DATABASE_URL")
        if database_url:
            _connection = psycopg.connect(database_url, sslmode="disable", **options)
        else:
            host = os.environ["DB_HOST"]
            port = int(os.environ.get("DB_PORT", "5432"))
            user = os.environ["DB_USER"]
            region = os.environ["AWS_REGION"]
            # The token is signed locally (no network call) and is valid for 15
            # minutes. Make a new one for every new connection; never cache it.
            token = boto3.client("rds", region_name=region).generate_db_auth_token(
                DBHostname=host, Port=port, DBUsername=user, Region=region,
            )
            _connection = psycopg.connect(
                host=host,
                port=port,
                dbname=os.environ.get("DB_NAME", "postgres"),
                user=user,
                password=token,
                sslmode="verify-full",
                sslrootcert=str(CA_BUNDLE),
                **options,
            )
    except Exception:
        raise DatabaseUnavailable("Database is unavailable.") from None
    return _connection


@contextmanager
def transaction(conn=None):
    """Commit one unit of work, or roll it back when an exception occurs.

    Reads also use this scope so a warm connection is not left in a transaction.
    """
    conn = get_connection() if conn is None else conn
    try:
        with conn.transaction():
            yield conn
    except (psycopg.OperationalError, psycopg.InterfaceError):
        raise DatabaseUnavailable("Database is unavailable.") from None
