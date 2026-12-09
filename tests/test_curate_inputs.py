from radar.editorial.curate import _fit_input


def test_curator_input_is_shortened_until_it_fits():
    rows = [{"why": "w" * 100, "what": "x" * 150} for _ in range(3)]

    def count(_, payload):
        return sum(len(r["why"]) + len(r["what"]) for r in payload["candidates"])

    fitted = _fit_input(rows, "", count, 300)
    assert [(len(r["why"]), len(r["what"])) for r in fitted] == [(0, 80)] * 3
