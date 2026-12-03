import hashlib
import json
from shutil import copytree

import pytest

from radar.editorial.curate import run_recorded_shadow
from test_editorial_fixtures import FIXTURE


@pytest.fixture
def shadow(tmp_path):
    data = tmp_path / "data"
    copytree(FIXTURE, data)
    manifest = json.loads((data / "research-manifest.json").read_bytes())
    manifest["published"]["files"] = {
        name: digest
        for name, digest in manifest["published"]["files"].items()
        if (data / name).exists()
    }
    (data / "manifest.json").write_text(json.dumps(manifest))
    return data, data / "recorded/2026-12-01.json", tmp_path / "out"


def test_recorded_run_and_replay_keep_public_bytes(shadow):
    data, recorded, destination = shadow

    def hashes():
        return {
            p: hashlib.sha256(p.read_bytes()).hexdigest() for p in data.rglob("*.json")
        }

    before = hashes()
    path, replay = run_recorded_shadow(data, recorded, destination)
    report = json.loads(path.read_bytes())
    assert not replay and report["model_calls"] == 0
    assert [story["content"]["type"] for story in report["feed"]["stories"]] == [
        "story",
        "chat",
    ]
    assert run_recorded_shadow(data, recorded, destination) == (path, True)
    assert hashes() == before


def test_zero_story_day(shadow):
    data, recorded, destination = shadow
    recorded.write_text('{"curator":{"ranked_card_ids":[]},"editor":{}}')
    path, _ = run_recorded_shadow(data, recorded, destination)
    assert json.loads(path.read_bytes())["feed"]["stories"] == []


@pytest.mark.parametrize("refill_succeeds", [True, False])
def test_invalid_claim_drops_and_refills_once(shadow, refill_succeeds):
    data, recorded, destination = shadow
    raw = json.loads(recorded.read_bytes())
    first = raw["curator"]["ranked_card_ids"][0]
    template = raw["editor"][first]
    briefing = json.loads((data / "briefings/2026-12-01.json").read_bytes())
    candidates = [
        card
        for card in briefing["cards"]
        if card["card_id"] not in raw["editor"]
        and all(claim["status"] == "supported" for claim in card["claims"])
    ][:5]
    raw["curator"]["ranked_card_ids"] += [card["card_id"] for card in candidates[:5]]
    raw["editor"][first]["content"] = {
        "type": "story",
        "paragraphs": [{"text": "근거 누락", "claim_ids": ["unknown"]}],
    }
    # Generate a complete snapshot so the extra cards can be addressed by the Editor.
    from datetime import date
    from pathlib import Path

    from radar.editorial.build import publish_editorial
    from radar.models import Manifest

    research = Manifest.model_validate_json(
        (data / "manifest.json").read_bytes()
    ).published
    editorial_path = data / "editorial/manifest.json"
    manifest = json.loads(editorial_path.read_bytes())
    manifest["source_history_sha256"] = "0" * 64
    editorial_path.write_text(json.dumps(manifest))
    assert (
        publish_editorial(
            data,
            date(2026, 12, 1),
            research.run_id,
            preview=True,
            config=Path("config"),
        )
        == "ok"
    )
    technologies = {}
    for path in (data / "editorial/tech").glob("*.json"):
        detail = json.loads(path.read_bytes())
        technologies.update(
            (article["card_id"], detail["technology_id"])
            for article in detail["articles"]
        )

    for key, story in raw["editor"].items():
        story["technology_id"] = technologies[key]

    for index, card in enumerate(candidates):
        if index == 3 and not refill_succeeds:
            continue
        key = card["card_id"]
        raw["editor"][key] = {
            **template,
            "story_id": key,
            "technology_id": technologies[key],
            "primary_card_id": key,
            "source_card_ids": [key],
            "what": card["what"][0],
            "why": None,
            "related_card_ids": [],
            "content": {"type": "story", "paragraphs": [card["what"][0]]},
        }
    recorded.write_text(json.dumps(raw))
    path, _ = run_recorded_shadow(data, recorded, destination)
    result = json.loads(path.read_bytes())
    assert result["dropped"][0]["code"] == "unsupported_claim"
    assert len(result["feed"]["stories"]) == (5 if refill_succeeds else 4)
    assert all(
        story["primary_card_id"] != candidates[4]["card_id"]
        for story in result["feed"]["stories"]
    ), result["dropped"]


def test_shadow_failure_leaves_public_files_and_no_output(shadow, monkeypatch):
    from radar.publish import StageFailure

    data, recorded, destination = shadow
    manifest = data / "editorial/manifest.json"
    feed = data / "editorial/feeds/2026-12-01.json"
    before = manifest.read_bytes(), feed.read_bytes()
    monkeypatch.setenv("RADAR_FAIL_STAGE", "editorial")
    with pytest.raises(StageFailure):
        run_recorded_shadow(data, recorded, destination)
    assert (manifest.read_bytes(), feed.read_bytes()) == before
    assert not destination.exists()
