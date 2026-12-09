from radar.editorial.curate import _fit_input


def test_curator_input_is_shortened_until_it_fits():
    rows = [{"why": "w" * 100, "what": "x" * 150} for _ in range(3)]

    def count(_, payload):
        return sum(len(r["why"]) + len(r["what"]) for r in payload["candidates"])

    fitted = _fit_input(rows, "", count, 300)
    assert [(len(r["why"]), len(r["what"])) for r in fitted] == [(0, 80)] * 3


def test_chief_input_trimmed_by_score():
    scores = [50, 10, 90, 30, 70] * 16 + [20]  # 81 cards, as on a busy day
    rows = [
        {"card_id": f"c{i:02d}", "score": score, "why": "w" * 100, "what": "x" * 150}
        for i, score in enumerate(scores)
    ]

    def count(_, payload):
        return sum(len(r["why"]) + len(r["what"]) for r in payload["candidates"])

    fitted = _fit_input(rows, "", count, 80 * 40)
    assert len(fitted) == 40
    assert count("", {"candidates": fitted}) <= 80 * 40
    # The first sentence of what stays; low formula scores leave first.
    assert {len(r["what"]) for r in fitted} == {80}
    assert min(r["score"] for r in fitted) >= max(
        r["score"] for r in rows if r not in fitted
    )
    # Survivors keep their original order.
    assert [r["card_id"] for r in fitted] == sorted(r["card_id"] for r in fitted)
