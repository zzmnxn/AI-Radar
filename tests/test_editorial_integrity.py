import json
from hashlib import sha256
from shutil import copytree

import pytest

from radar.editorial.models import validate_editorial
from radar.models import Manifest, load_briefing
from test_editorial_fixtures import FIXTURE

FEED = "editorial/feeds/2026-12-01.json"


@pytest.fixture
def snapshot(tmp_path):
    copytree(FIXTURE, tmp_path, dirs_exist_ok=True)
    research = Manifest.model_validate_json(
        (tmp_path / "research-manifest.json").read_bytes()
    ).published
    cards = {
        card.card_id: card
        for path in (tmp_path / "briefings").glob("*.json")
        for card in load_briefing(path.read_bytes()).cards
    }
    return tmp_path, research, cards


def rewrite(root, path, change, *, update_hash=True):
    target = root / path
    payload = json.loads(target.read_bytes())
    change(payload)
    raw = json.dumps(payload, ensure_ascii=False).encode()
    target.write_bytes(raw)
    if update_hash:
        rewrite(
            root,
            "editorial/manifest.json",
            lambda manifest: manifest["files"].update({path: sha256(raw).hexdigest()}),
            update_hash=False,
        )


def test_rejects_missing_claim_id(snapshot):
    rewrite(
        snapshot[0],
        FEED,
        lambda feed: feed["stories"][0]["what"].update(claim_ids=["unknown"]),
    )
    with pytest.raises(ValueError, match="unknown_claim_id"):
        validate_editorial(*snapshot)


def test_rejects_dangling_card_id(snapshot):
    rewrite(
        snapshot[0],
        FEED,
        lambda feed: feed["stories"][0].update(related_card_ids=["card_missing"]),
    )
    with pytest.raises(ValueError, match="unknown_card_id"):
        validate_editorial(*snapshot)


def test_rejects_changed_bytes_same_manifest_sha(snapshot):
    target = snapshot[0] / FEED
    target.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash_mismatch"):
        validate_editorial(*snapshot)


def test_v1_card_in_archive_without_facts(snapshot):
    validate_editorial(*snapshot)
    archive = json.loads((snapshot[0] / "editorial/archive.json").read_bytes())
    legacy = next(
        item for item in archive["items"] if item["briefing_date"] == "2026-11-27"
    )
    assert not hasattr(snapshot[2][legacy["representative_card_id"]], "claims")


def test_rejects_duplicate_manifest_key(snapshot):
    target = snapshot[0] / "editorial/manifest.json"
    raw = target.read_text()
    marker = f'"{FEED}":'
    entry = next(line for line in raw.splitlines() if marker in line)
    duplicate = entry.rstrip(",") + ","
    target.write_text(raw.replace(entry, f"{duplicate}\n{entry}", 1))
    with pytest.raises(ValueError, match="schema_invalid"):
        validate_editorial(*snapshot)


def test_rejects_unlisted_public_file(snapshot):
    (snapshot[0] / "editorial/tech/extra.json").write_text("{}")
    with pytest.raises(ValueError, match="unlisted_file"):
        validate_editorial(*snapshot)
