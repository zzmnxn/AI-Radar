"""RADAR_TEST_DATABASE_URL must point to a disposable PostgreSQL database."""

import os

import pytest

from radar import ingest_store


def test_run_usage_is_recorded_and_upserted():
    if "RADAR_TEST_DATABASE_URL" not in os.environ:
        pytest.skip("requires disposable PostgreSQL")
    import psycopg

    usage = {
        "cluster": {
            "calls": 1,
            "input_tokens": 10,
            "output_tokens": 5,
            "cost_usd": "0.001",
        }
    }
    with psycopg.connect(os.environ["RADAR_TEST_DATABASE_URL"]) as db:
        db.execute("CREATE SCHEMA radar_test")
        db.execute("SET LOCAL search_path TO radar_test")
        ingest_store.migrate(db)
        for _ in range(2):
            assert ingest_store.record_run_usage(db, "run-1", usage)
        rows = db.execute(
            "SELECT stage, calls FROM run_stage_usage WHERE run_id = 'run-1'"
        ).fetchall()
        db.rollback()
    assert rows == [("cluster", 1)]
