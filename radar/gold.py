"""Store private evaluation cases and their labels in PostgreSQL."""

import hashlib
import json

from .normalize import canonical_url


def case_id(origin, title, url=None):
    """Derive a stable key from the normalized URL or the origin and title."""
    identity = canonical_url(url) if url else json.dumps([origin, title])
    return hashlib.sha256(identity.encode()).hexdigest()


def split_for(case_id):
    digest = hashlib.sha256(case_id.encode()).digest()
    return "holdout" if digest[0] < 64 else "dev"


def upsert_items(db, items):
    """Store metadata from item mappings, deriving case_id and split."""
    from psycopg.types.json import Jsonb

    rows = []
    for item in items:
        origin, title, url = item["origin"], item["title"], item.get("url")
        key = case_id(origin, title, url)
        stratum = item.get("stratum")
        rows.append(
            (
                key,
                origin,
                split_for(key),
                Jsonb(stratum) if stratum is not None else None,
                title,
                item.get("description"),
                url,
                item.get("source_kind"),
                item.get("published_at"),
                item.get("event_id"),
            )
        )
    with db.cursor() as cur:
        cur.executemany(
            """INSERT INTO gold_item
                 (case_id, origin, split, stratum, title, description, url,
                  source_kind, published_at, event_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (case_id) DO UPDATE SET
                 origin = excluded.origin, split = excluded.split,
                 stratum = excluded.stratum, title = excluded.title,
                 description = excluded.description, url = excluded.url,
                 source_kind = excluded.source_kind,
                 published_at = excluded.published_at, event_id = excluded.event_id""",
            rows,
        )


def upsert_labels(db, labels):
    """Store label mappings keyed by case_id, with the last value winning."""
    rows = []
    for row in labels:
        label = row.get("label")
        if label not in ("must", "useful", "skip", "unknown"):
            raise ValueError("label must be one of must, useful, skip, unknown")
        rows.append((row["case_id"], label, row.get("note")))
    with db.cursor() as cur:
        cur.executemany(
            """INSERT INTO gold_label (case_id, label, note) VALUES (%s, %s, %s)
               ON CONFLICT (case_id) DO UPDATE SET
                 label = excluded.label, note = excluded.note,
                 labeled_at = excluded.labeled_at""",
            rows,
        )


def load(db, split=None):
    """Return item mappings with label fields, including unlabeled items."""
    from psycopg.rows import dict_row

    query = """SELECT i.*, l.label, l.note, l.labeled_at
               FROM gold_item i LEFT JOIN gold_label l USING (case_id)"""
    params = ()
    if split is not None:
        query += " WHERE i.split = %s"
        params = (split,)
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(query + " ORDER BY i.case_id", params).fetchall()
