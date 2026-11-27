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
                "dev" if origin == "legacy91" else split_for(key),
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
                 published_at = excluded.published_at, event_id = excluded.event_id
               WHERE gold_item.origin != 'legacy91' OR excluded.origin = 'legacy91'""",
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


def stratified(groups, n, seed):
    import random

    rng = random.Random(seed)
    groups = {k: list(groups[k]) for k in sorted(groups)}
    minimum = sum(min(2, len(rows)) for rows in groups.values())
    if n < minimum:
        raise ValueError(f"stratified sample needs at least {minimum} cases")
    result = []
    for rows in groups.values():
        rng.shuffle(rows)
        result.extend(rows.pop() for _ in range(min(2, len(rows))))
    while len(result) < n and (keys := [k for k, v in groups.items() if v]):
        key = rng.choices(
            keys, [len(groups[k]) * (3 if k[-1] == "near" else 1) for k in keys]
        )[0]
        result.append(groups[key].pop())
    return result


def event_item(event):
    from .prefilter import primary_ref

    ref = primary_ref(event)
    return dict(
        origin="sample",
        title=event.title,
        url=str(ref.link_target_url or ref.canonical_url),
        event_id=event.event_id,
        source_kind=ref.source_class,
        published_at=ref.published_at,
    )


def sample(events, sources, settings, n, seed, *, existing=()):
    from collections import defaultdict
    from .prefilter import interest_categories, prescore, primary_ref

    groups = defaultdict(list)
    ids = {row["event_id"] for row in existing}
    seen = {row["case_id"] for row in existing}
    weights = {cat.id: cat.weight for cat in settings.interests.categories}
    for event in sorted(events, key=lambda e: e.event_id):
        ref = primary_ref(event)
        source = sources.get(ref.source_id)
        item = event_item(event)
        key = case_id("sample", event.title, item["url"])
        if not source or event.event_id in ids or key in seen:
            continue
        seen.add(key)
        cats = interest_categories(event.title, settings.interests)
        refs = [m.ref for m in event.members]
        independent = min(
            len({r.org for r in refs}),
            len({canonical_url(r.link_target_url or r.canonical_url) for r in refs}),
        )
        official = any(
            m.role in {"primary", "official"} and m.ref.source_class == "official"
            for m in event.members
        )
        hn = max(r.metrics.hn_points or 0 for r in refs)
        score = prescore(
            sum(weights[c] for c in cats),
            source,
            False,
            official,
            independent,
            hn if hn >= settings.pipeline.hn_min_points else 0,
            0,
        )
        margin = score - settings.pipeline.explore_min_prescore
        band = "near" if abs(margin) <= 5 else "high" if margin > 0 else "low"
        layer = (
            ref.source_class,
            source.engineering,
            cats[0] if cats else "outside",
            band,
        )
        item["stratum"] = dict(
            zip(("source_class", "engineering", "category", "band"), layer, strict=True)
        )
        groups[layer].append(item)
    return stratified(groups, n, seed)


def import_legacy(db, events, rows):
    urls, titles = {}, {}
    for event in events:
        for member in event.members:
            for url in (member.ref.canonical_url, member.ref.link_target_url):
                if url:
                    urls[canonical_url(url)] = event
        titles[event.title.casefold().strip()] = event
    for row in rows:
        if row["l"] == "-":
            continue
        event = urls.get(canonical_url(row["url"])) if row.get("url") else None
        event = event or titles.get(row["title"].casefold().strip())
        item = (
            event_item(event)
            if event
            else dict(
                title=row["title"],
                url=row.get("url"),
                published_at=row.get("date") or None,
            )
        )
        item["origin"] = "legacy91"
        upsert_items(db, [item])
        key = case_id("legacy91", item["title"], item["url"])
        upsert_labels(
            db,
            [
                dict(
                    case_id=key,
                    label={"m": "must", "u": "useful", "s": "skip"}[row["l"]],
                )
            ],
        )


def register(commands):
    from pathlib import Path

    gold = commands.add_parser("gold").add_subparsers(dest="mode", required=True)
    cmd = gold.add_parser("sample")
    cmd.add_argument("--n", type=int, default=100)
    cmd.add_argument("--seed", type=int, default=1)
    cmd.add_argument("--legacy", type=Path)
    cmd.add_argument("--data", type=Path, default=Path("data"))
    cmd = gold.add_parser("import")
    cmd.add_argument("--origin", required=True, choices=["retro"])
    cmd.add_argument("file", type=Path)
    gold.add_parser("label-page").add_argument("--out", required=True, type=Path)
    gold.add_parser("import-labels").add_argument("file", type=Path)
    return gold


def command(args):
    from collections import Counter
    from pathlib import Path
    from .collect import load_sources
    from .deduplicate import load_events
    from .ingest_store import connect
    from .prefilter import load_candidate_settings

    if args.mode == "label-page":
        with connect() as db:
            args.out.write_text(label_page(load(db)), encoding="utf-8")
        return
    if args.mode == "import-labels":
        with connect() as db:
            import_labels(db, args.file)
        return
    if args.mode == "import":
        with connect() as db:
            upsert_items(db, retro_items(args.file))
        return

    events = load_events(args.data)
    sources = {s.id: s for s in load_sources(Path("config/sources.yaml"))}
    with connect() as db:
        if args.legacy:
            import_legacy(db, events, json.loads(args.legacy.read_text()))
        items = sample(
            events,
            sources,
            load_candidate_settings(Path("config")),
            args.n,
            args.seed,
            existing=load(db),
        )
        upsert_items(db, items)
    for layer, count in sorted(
        Counter(tuple(item["stratum"].values()) for item in items).items()
    ):
        print(*layer, count, sep="\t")


def retro_items(path):
    from datetime import date
    from urllib.parse import urlsplit

    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if set(row) != {
            "title",
            "published_at",
            "url",
            "description",
            "why_candidate",
        } or not all(isinstance(v, str) and v.strip() for v in row.values()):
            raise ValueError("invalid retro metadata")
        url = urlsplit(row["url"])
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("invalid retro URL")
        date.fromisoformat(row["published_at"])
        # Older retro files contain only official announcements and have no prefix.
        attribution = row["why_candidate"].partition(" · ")[0]
        kind = {"커뮤니티 원문": "community", "기관 연구": "research"}.get(
            attribution, "official"
        )
        rows.append({**row, "origin": "retro", "source_kind": kind})
    return rows


def label_page(items):
    from pathlib import Path

    rows = [
        {k: r.get(k) for k in ("case_id", "title", "description", "url")}
        for r in items
        if r["label"] is None
    ]
    for row in rows:
        if not (row["url"] or "").startswith(("http://", "https://")):
            row["url"] = None
    data = json.dumps(rows, ensure_ascii=False).replace("<", r"\u003c")
    template = Path(__file__).with_name("label_page.html").read_text()
    return template.replace(
        "__HASH__", hashlib.sha256(data.encode()).hexdigest()
    ).replace("__CASES__", data)


def import_labels(db, path):
    upsert_labels(db, json.loads(path.read_text(encoding="utf-8")))
