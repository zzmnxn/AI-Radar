import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from radar.editorial.models import (
    EditorialArchiveV1,
    EditorialFeedV1,
    EditorialManifestV1,
    EditorialRelationV1,
    EditorialTechV1,
)
from test_editorial_fixtures import FIXTURE


@pytest.mark.parametrize(
    ("model", "path"),
    [
        (EditorialFeedV1, "editorial/feeds/2026-12-01.json"),
        (EditorialArchiveV1, "editorial/archive.json"),
        (EditorialTechV1, "editorial/tech/gh-arvindell-sessiongraph.json"),
        (EditorialManifestV1, "editorial/manifest.json"),
        (EditorialRelationV1, "relation.json"),
    ],
    ids=["feed", "archive", "tech", "manifest", "relation"],
)
def test_roundtrip(model, path):
    source = (FIXTURE / path).read_bytes()
    parsed = model.model_validate_json(source)
    name = model.__name__.removeprefix("Editorial").removesuffix("V1").lower()
    schema = (
        Path(__file__).resolve().parents[1] / f"schemas/editorial-{name}.schema.json"
    )
    assert json.loads(schema.read_bytes()) == model.model_json_schema()
    assert model.model_validate_json(parsed.model_dump_json()) == parsed


@pytest.mark.parametrize(
    "path",
    [
        "editorial/tech/../a.json",
        "editorial/archive/2026.json",
        "editorial/manifest.json",
        "editorial/tech/a.json\n",
        "editorial/feeds/2026-02-30.json",
        "state/private.json",
    ],
)
def test_rejects_bad_public_path(path):
    payload = json.loads((FIXTURE / "editorial/manifest.json").read_bytes())
    payload["files"][path] = "a" * 64
    with pytest.raises(ValidationError, match="files"):
        EditorialManifestV1.model_validate(payload)


def test_rejects_duplicate_story():
    payload = json.loads((FIXTURE / "editorial/feeds/2026-12-01.json").read_bytes())
    duplicate = payload["stories"][0] | {"headline": "다른 제목"}
    payload["stories"].append(duplicate)
    with pytest.raises(ValidationError, match="duplicate story_id"):
        EditorialFeedV1.model_validate(payload)


def test_rejects_markup():
    payload = json.loads((FIXTURE / "editorial/feeds/2026-12-01.json").read_bytes())
    payload["stories"][0]["headline"] = "<b>제목</b>"
    with pytest.raises(ValidationError, match="headline"):
        EditorialFeedV1.model_validate(payload)
