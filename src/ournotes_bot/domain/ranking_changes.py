# L3
# Input: chronological observations of one edition, event/season and board.
# Output: observed player movements, peak ranks and 12 time-aligned score changes.
# Pos: Domain / Shared song and arena leaderboard statistics.
# Effects: no I/O, no profile data stored in the result.
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .player_watch import Frame
from .regions import REGIONS

HOUR = 3_600_000
DAY = 24 * HOUR
COLUMNS = 12


@dataclass(frozen=True)
class Movement:
    previous: int | None
    best: int | None
    entry: str
    gains: tuple[int | None, ...]


@dataclass(frozen=True)
class BoardChanges:
    observed: int
    prior_stamp: int | None
    step: int
    rows: dict[int, Movement]


def _day(stamp, zone):
    return datetime.fromtimestamp(stamp / 1000, zone).date()


def _buckets(frames, stamp, step):
    # Latest sample at or before each rolling boundary. Never reuse an observation
    # for two edges or turn a missing sample into a zero score.
    edges = [None] * (COLUMNS + 1)
    for sample in frames:
        age = stamp - sample.stamp
        if 0 <= age < len(edges) * step:
            edges[COLUMNS - age // step] = sample
    return edges


def _sample(frames, observed, end):
    remaining = end - observed if end else DAY + 1
    steps = []
    if remaining <= 6 * HOUR:
        steps.append(HOUR // 2)
    if remaining <= DAY:
        steps.append(2 * HOUR)
    steps.append(DAY)
    for step in steps:
        edges = _buckets(frames, observed, step)
        if any(a and b and not a.rows.keys().isdisjoint(b.rows)
               for a, b in zip(edges, edges[1:])):
            break
    return step, edges


def prior_movement(prior: Frame | None, player, current, *, seen_before):
    """A missing ID proves an entry only against a complete previous-day top 100."""
    if prior is None:
        return None, ''
    previous = prior.rows.get(player)
    if previous:
        return previous.rank, ''
    if prior.complete and current and current.position is not None and current.position <= 100 and current.rank is not None:
        return None, 'RE' if seen_before else 'NEW'
    return None, ''


def board_changes(frames: tuple[Frame, ...], current: Frame, region, *, end=None,
                  score_limit=None, arena=False) -> BoardChanges:
    """The last local day stays pinned to the event end, even on later archive reads."""
    zone = REGIONS[region].tz
    stop = min(current.stamp, end) if end else current.stamp
    yesterday = _day(stop, zone) - timedelta(days=1)
    # Post-close duplicate polls are a single endpoint, not extra days of inactivity.
    history = [f for f in frames if f.stamp < current.stamp]
    older = [f for f in history if f.stamp < stop]
    final = Frame(stop, current.rows, current.complete)
    prior = next((f for f in reversed(older) if _day(f.stamp, zone) == yesterday), None)
    gaps = [f.stamp for f in history if f.truncated]
    if prior and gaps and prior.stamp <= gaps[-1]:
        prior = None
    step, edges = _sample([*older, final], stop, end)
    # Use the real instant when checking the final observation for interruptions.
    edges[-1] = current
    adjacent = [a and b and not any(a.stamp <= gap < b.stamp for gap in gaps)
                for a, b in zip(edges, edges[1:])]
    scores = {frame.stamp: {} for frame in edges if frame}
    peaks, earlier, high = {}, set(), {}
    for frame in (*history, current):
        for player, item in frame.rows.items():
            if player not in current.rows:
                continue
            if item.rank is not None:
                peaks[player] = min(item.rank, peaks.get(player, item.rank))
            if prior and frame.stamp < prior.stamp and item.position is not None and item.position <= 100:
                earlier.add(player)
            value = item.comparison_score(score_limit)
            if value is None or not arena and value < high.get(player, value):
                continue
            high[player] = value
            if frame.stamp in scores:
                scores[frame.stamp][player] = value
        if frame.truncated:
            high.clear()
    rows = {}
    for player, row in current.rows.items():
        if row.position is None:
            continue
        previous, entry = prior_movement(prior, player, row, seen_before=player in earlier)
        values = [scores[f.stamp].get(player) if f else None for f in edges]
        changes = tuple(b - a if linked and a is not None and b is not None else None
                        for linked, a, b in zip(adjacent, values, values[1:]))
        rows[row.position] = Movement(previous, peaks.get(player), entry, changes)
    return BoardChanges(stop, prior.stamp if prior else None, step, rows)


def hourly_gains(points, observed, score):
    """AP of a fixed position (not its owner) for the five-band overview."""
    if observed is None or score is None:
        return ()
    values = [None] * COLUMNS + [score]
    stamps = [-1] * COLUMNS
    # Each game time zone has a whole-hour offset. An observation a few seconds
    # early or late relative to the current poll still belongs to its clock hour.
    for stamp, ap in points:
        age = observed // HOUR - stamp // HOUR
        if 1 <= age <= COLUMNS and ap is not None and stamp >= stamps[-age]:
            stamps[-age] = stamp
            values[COLUMNS - age] = ap
    return tuple(b - a if a is not None and b is not None else None
                 for a, b in zip(values, values[1:]))
