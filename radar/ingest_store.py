"""Observation database: schema migrations and per-run model usage."""

import os
import sys
from pathlib import Path


def _root_certificates():
    """Bundled libpq builds may not find the OS trust store; name the file."""
    import ssl

    paths = ssl.get_default_verify_paths()
    for candidate in (
        paths.cafile,
        paths.openssl_cafile,
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/ssl/cert.pem",
    ):
        if candidate and os.path.isfile(candidate):
            return candidate
    return "system"


def connect(*, url_env="DATABASE_URL"):
    import psycopg

    from psycopg.conninfo import conninfo_to_dict

    dsn = os.environ[url_env]
    host = conninfo_to_dict(dsn).get("host", "")
    options = (
        {}
        if host in {"localhost", "127.0.0.1", "::1"} or host.startswith("/")
        else {"sslmode": "verify-full", "sslrootcert": _root_certificates()}
    )
    try:
        return psycopg.connect(dsn, connect_timeout=10, **options)
    except psycopg.OperationalError as exc:
        # The message can carry the host or user, so only a category is printed.
        text = str(exc).lower()
        category = next(
            (
                name
                for name, words in (
                    ("auth", ("password", "authentication", "role")),
                    ("tls", ("ssl", "certificate", "tls")),
                    ("dns", ("translate host", "name or service", "resolve")),
                    ("timeout", ("timeout", "timed out")),
                )
                if any(word in text for word in words)
            ),
            "other",
        )
        print(f"ingest-db connect failed: {category}", file=sys.stderr)
        raise


def migrate(db):
    for migration in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
        db.execute(migration.read_text(encoding="utf-8"))


def command(mode):
    with connect() as db:
        if mode == "migrate":
            migrate(db)


def record_run_usage(db, run_id, usage_by_stage):
    import logging

    try:
        with db.transaction(), db.cursor() as cur:
            cur.executemany(
                """INSERT INTO run_stage_usage (run_id,stage,calls,input_tokens,output_tokens,cost_usd)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (run_id,stage) DO UPDATE SET
                calls=excluded.calls,input_tokens=excluded.input_tokens,output_tokens=excluded.output_tokens,cost_usd=excluded.cost_usd""",
                [
                    (
                        run_id,
                        stage,
                        row["calls"],
                        row["input_tokens"],
                        row["output_tokens"],
                        row["cost_usd"],
                    )
                    for stage, row in usage_by_stage.items()
                ],
            )
        return True
    except Exception as exc:
        logging.warning("Run observation write failed (%s)", type(exc).__name__)
        return False
