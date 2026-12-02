"""Database connection for registration; credentials remain in Secrets Manager."""
import json
import os
from pathlib import Path


def connect():
    import boto3
    import psycopg
    from psycopg.rows import dict_row

    secret = json.loads(boto3.client("secretsmanager").get_secret_value(
        SecretId=os.environ["DB_SECRET_ARN"])["SecretString"])
    return psycopg.connect(
        host=os.environ["DB_HOST"], port=5432, dbname=os.environ.get("DB_NAME", "postgres"),
        user=secret["username"], password=secret["password"], sslmode="verify-full",
        sslrootcert=str(Path(__file__).with_name("rds-global-bundle.crt")),
        connect_timeout=5, row_factory=dict_row,
    )
