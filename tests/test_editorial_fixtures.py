from hashlib import sha256
from pathlib import Path

from radar.models import Manifest, load_briefing

FIXTURE = Path(__file__).parent / "fixtures/editorial"


def test_fixture_manifest_hashes():
    research = Manifest.model_validate_json(
        (FIXTURE / "research-manifest.json").read_bytes()
    ).published
    days = {}
    for day in ("2026-11-27", "2026-11-29", "2026-11-30", "2026-12-01"):
        path = f"briefings/{day}.json"
        raw = (FIXTURE / path).read_bytes()
        assert sha256(raw).hexdigest() == research.files[path]
        days[day] = load_briefing(raw)
    assert len(days["2026-12-01"].cards) == 42
    assert "card_cead9c97fad0ee4e" in {c.card_id for c in days["2026-11-29"].cards}
    assert "card_43bd9511fcdd378a" in {c.card_id for c in days["2026-12-01"].cards}
    assert any("Deskchap" in c.title_ko for c in days["2026-12-01"].cards)
    assert any("datasette-charts" in c.title_ko for c in days["2026-11-30"].cards)
