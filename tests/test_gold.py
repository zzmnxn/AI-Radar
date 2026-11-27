"""RADAR_TEST_DATABASE_URL must point to a disposable PostgreSQL database."""

import os

import pytest

from radar import ingest_store


def test_case_id_uses_canonical_url_or_origin_and_title():
    from radar.gold import case_id

    url = "https://example.test/article?id=1"
    expected = case_id("sample", "Example article", url)
    assert expected == case_id("sample", "Example article", url)
    assert expected == case_id("retro", "Other title", f"{url}&utm_source=fake#part")
    assert expected != case_id("sample", "Example article", url.replace("1", "2"))
    fallback = case_id("sample", "Example article")
    assert fallback == case_id("sample", "Example article", "")
    assert fallback != case_id("retro", "Example article")
    assert fallback != case_id("sample", "Other title")


def test_split_is_deterministic_and_roughly_one_quarter_holdout():
    from radar.gold import case_id, split_for

    cases = [case_id("sample", f"Example article {i}") for i in range(1000)]
    splits = [split_for(key) for key in cases]
    assert splits == [split_for(key) for key in cases]
    assert set(splits) == {"dev", "holdout"}
    assert 200 <= splits.count("holdout") <= 300


@pytest.mark.parametrize("label", ["invalid", None])
def test_invalid_label_is_rejected_before_using_db(label):
    from radar.gold import upsert_labels

    with pytest.raises(ValueError, match="label"):
        upsert_labels(None, [{"case_id": "example", "label": label}])


def test_migrate_is_idempotent():
    if "RADAR_TEST_DATABASE_URL" not in os.environ:
        pytest.skip("requires disposable PostgreSQL")
    import psycopg

    with psycopg.connect(os.environ["RADAR_TEST_DATABASE_URL"]) as db:
        db.execute("CREATE SCHEMA radar_gold_migration")
        db.execute("SET LOCAL search_path TO radar_gold_migration")
        ingest_store.migrate(db)
        db.execute("INSERT INTO ingest_event VALUES ('fake-event', '{}')")
        ingest_store.migrate(db)
        assert {
            name
            for (name,) in db.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
            )
        } == {
            "source_cursor",
            "source_item",
            "document",
            "discovery_edge",
            "ingest_event",
            "fetch_job",
            "run_stage_usage",
            "screen_verdict",
            "experiment_run",
            "judgment_cache",
            "gold_item",
            "gold_label",
        }
        assert db.execute("SELECT event_id FROM ingest_event").fetchall() == [
            ("fake-event",)
        ]
        assert db.execute("SELECT count(*) FROM gold_item").fetchone() == (0,)
        db.rollback()


def test_gold_round_trip_and_label_overwrite():
    if "RADAR_TEST_DATABASE_URL" not in os.environ:
        pytest.skip("requires disposable PostgreSQL")
    import psycopg

    from radar import gold

    with psycopg.connect(os.environ["RADAR_TEST_DATABASE_URL"]) as db:
        db.execute("CREATE SCHEMA radar_gold_round_trip")
        db.execute("SET LOCAL search_path TO radar_gold_round_trip")
        ingest_store.migrate(db)
        item = {
            "origin": "sample",
            "title": "Example article",
            "description": "First version",
            "url": "https://example.test/article?utm_source=fake",
            "stratum": {"source": "example"},
        }
        key = gold.case_id(item["origin"], item["title"], item["url"])
        split = gold.split_for(key)
        gold.upsert_items(db, [item])
        before = gold.load(db)[0]
        assert (before["case_id"], before["split"], before["label"]) == (
            key,
            split,
            None,
        )
        assert before["stratum"] == item["stratum"]
        assert before["event_id"] is None

        gold.upsert_labels(db, [{"case_id": key, "label": "skip", "note": "fake"}])
        assert gold.load(db)[0]["label"] == "skip"
        gold.upsert_labels(db, [{"case_id": key, "label": "useful"}])
        gold.upsert_items(db, [{**item, "description": "Second version"}])
        (row,) = gold.load(db, split)
        assert row["description"] == "Second version"
        assert row["created_at"] == before["created_at"]
        assert row["label"] == "useful"
        assert row["note"] is None
        assert row["labeled_at"] is not None
        assert gold.load(db, "holdout" if split == "dev" else "dev") == []
        assert gold.load(db) == [row]

        with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
            gold.upsert_labels(db, [{"case_id": "missing", "label": "unknown"}])
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute("UPDATE gold_label SET label = 'invalid'")
        db.rollback()


def test_stratified_selection_covers_small_groups_and_is_seeded():
    from radar.gold import stratified

    groups = {("a",): list(range(9)), ("near",): list(range(10, 20))}
    first = stratified(groups, 6, 3)
    assert first == stratified(groups, 6, 3)
    assert len(set(first)) == 6
    assert sum(i < 10 for i in first) >= 2
    assert sum(i >= 10 for i in first) >= 2
    with pytest.raises(ValueError):
        stratified(groups, 3, 3)


def test_retro_public_corpus():
    from collections import Counter
    from pathlib import Path
    from radar.gold import retro_items

    rows = retro_items(Path("evals/retro-candidates.jsonl"))
    assert 45 <= len(rows) <= 55
    kinds = Counter(row["source_kind"] for row in rows)
    assert kinds["community"] >= 0.30 * len(rows)
    assert kinds["official"] <= 0.60 * len(rows)
    assert 4 <= sum("대비군" in row["why_candidate"] for row in rows) <= 6
    assert len({row["url"] for row in rows}) == len(rows)
    assert all(row["origin"] == "retro" for row in rows)


def test_label_page_export_roundtrip(tmp_path):
    if "RADAR_TEST_DATABASE_URL" not in os.environ:
        pytest.skip("requires disposable PostgreSQL")
    import json
    import psycopg
    from radar import gold

    with psycopg.connect(os.environ["RADAR_TEST_DATABASE_URL"]) as db:
        db.execute("CREATE SCHEMA radar_label_page")
        db.execute("SET LOCAL search_path TO radar_label_page")
        ingest_store.migrate(db)
        gold.upsert_items(
            db, [{"origin": "sample", "title": f"</script>{i}"} for i in range(4)]
        )
        page = gold.label_page(gold.load(db))
        assert "</script>0" not in page
        assert "localStorage" in page
        rows = [
            dict(case_id=r["case_id"], label=label)
            for r, label in zip(
                gold.load(db), ["must", "useful", "skip", "unknown"], strict=True
            )
        ]
        path = tmp_path / "export.json"
        path.write_text(json.dumps(rows))
        gold.import_labels(db, path)
        assert [r["label"] for r in gold.load(db)] == [r["label"] for r in rows]
        assert not any(r["case_id"] in gold.label_page(gold.load(db)) for r in rows)
        db.rollback()
