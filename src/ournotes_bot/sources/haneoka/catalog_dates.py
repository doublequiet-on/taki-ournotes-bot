# L3
# Input: one captured, access-scoped publication and its visible records.
# Output: first playable or debut day per visible ID, in that edition's local calendar.
# Pos: Sources / Haneoka catalog dates; see ../L2-2.md.
# Effects: no I/O, no access to the public/authorized sibling cache.
from datetime import date, datetime, timezone

from ...domain.info_catalog import CHALLENGE_EVENT, TRIAL_EVENT
from ...domain.regions import REGIONS
from .schedule_notices import notice_period
from .song_release import launch_song

_OPENING = date(2026, 9, 24)
_INITIAL = 1767193200000
# First-release master, both editions. Do not infer dates for future placeholders.
_LAUNCH_CARDS = {"cards": ("cardId", 60), "support-cards": ("supportCardId", 61)}


def _launch_card(resource, row):
    key, last = _LAUNCH_CARDS[resource]
    return 1 <= row.get(key, 0) <= last


def _stamp(row, key):
    values = row.get(key)
    value = values[0] if isinstance(values, list) and values else None
    return value if type(value) is int and 0 < value < 253402214400000 else None


def _first_play(row, document, server, difficulty):
    published = _stamp(row, "publishedAt")
    if difficulty:
        score = next((r for r in row.get("difficulty", ())
                      if r.get("difficultyName") == difficulty.lower()), None)
        if not score:
            return None
        if "publishedAt" in score:
            score_time = _stamp(score, "publishedAt")
            # A separately dated difficulty follows its own first playable day.
            if not score_time or not published or score_time != published:
                return score_time
    if not published or not row.get("eventPublishedAt"):
        return published
    for link in row.get("challengeEvents") or ():
        if not isinstance(link, dict):
            continue
        event = document.get("events", {}).get(str(link.get("id")))
        if not event or event.get("kind") != "game-event" or event.get("eventType") not in (CHALLENGE_EVENT, TRIAL_EVENT):
            continue
        start, end = _stamp(event, "startAt"), _stamp(event, "endAt")
        if (event.get("musicId") != row["musicId"] or not start or not end
                or not start < end < published or link.get("startAt") != start
                or row["eventPublishedAt"] != start):
            continue
        title = (event.get("title") or [""])[0]
        notice = notice_period(server, event["eventType"], int(event["id"]), title, start/1000, end/1000)
        published = notice.start_at * 1000 if notice else start
    return published


def _debut(row, document, region, resource, difficulty):
    stamp = (_first_play(row, document, region.catalog, difficulty)
             if resource == "songs" else _stamp(row, "releasedAt"))
    if stamp is None:
        return None
    if stamp == _INITIAL:
        if resource == "songs":
            levels = tuple(entry.get("playLevel") for entry in sorted(row["difficulty"], key=lambda v: v["difficulty"]))
            if not launch_song(row, levels):
                return None
        elif not _launch_card(resource, row):
            return None
        return stamp, _OPENING
    return stamp, datetime.fromtimestamp(stamp/1000, region.tz).date()


def release_days(catalog, resource, records, region=None, difficulty=""):
    """Evaluate only visible IDs. Two editions can share an ID but have different dates."""
    documents = (catalog.source_snapshot or {}).get("documents", {})
    regions = (region,) if region else (REGIONS["jp"], REGIONS["tw"])
    result = {}
    for record in records:
        candidates = []
        for current in regions:
            document = documents.get(current.catalog, {})
            row = document.get(resource, {}).get(str(record.id))
            if row and (debut := _debut(row, document, current, resource, difficulty)):
                candidates.append(debut)
        if candidates:
            result[record.id] = min(candidates, key=lambda pair: pair[0])[1]
        elif not documents and getattr(record, "start_at", None):
            # Legacy repositories provide ISO dates, not the raw master.
            try:
                dt = datetime.fromisoformat(record.start_at.replace("Z", "+00:00"))
            except ValueError:
                continue
            if dt.tzinfo is not None:
                dt = dt.astimezone(regions[0].tz)
            if dt.replace(tzinfo=dt.tzinfo or timezone.utc).timestamp()*1000 != _INITIAL:
                result[record.id] = dt.date()
    return result
