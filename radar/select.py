from datetime import timedelta

from .assemble import briefing_path
from .models import load_briefing

SHOWN_DAYS = 120


def recent_shown(data, day, published):
    rows = []
    if published is None:
        return rows
    indexed = any(name.startswith("index/") for name in published.files)
    for offset in range(1, SHOWN_DAYS + 1):
        date = day - timedelta(days=offset)
        name = briefing_path(date)
        path = data / name
        if date <= published.date and (
            name in published.files if indexed else path.is_file()
        ):
            briefing = load_briefing(path.read_bytes())
            rows.extend(shown_rows(briefing))
    return rows


def shown_rows(briefing):
    return [
        dict(
            date=briefing.date.isoformat(),
            event_id=card.event_id,
            revision=card.revision,
            card_id=card.card_id,
        )
        for card in briefing.cards
    ]
