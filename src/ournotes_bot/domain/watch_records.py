# L3
# Input: One player's verified, ascending whole-board observations.
# Output: Same-row achievements, score/deck changes, and a bounded rank trend.
# Pos: Domain / Personal standings and history.
# Effects: None.
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .player_watch import Entry, Frame
from .ranking_changes import prior_movement
from .regions import REGIONS

_DAY = 86_400_000


@dataclass(frozen=True)
class Period:
    identity: int
    title: str
    start: int | None
    end: int | None
    art: str = ''
    server: str = ''
    source: str = ''
    metadata_version: str = ''
    asset_version: str = ''

    @property
    def event_id(self):
        return str(self.identity)


@dataclass(frozen=True)
class Board:
    title: str
    music_id: str = ''
    art: str = ''
    band: int | None = None


@dataclass(frozen=True, repr=False)
class Change:
    stamp: int
    entry: Entry
    delta: int | None
    previous: int | None = None
    crossed: bool = False
    # None means unknown. Each pair is one slot's previous and new deck item.
    changes: tuple[tuple[dict, dict], ...] | None = ()

    @property
    def initial(self):
        return self.delta is None and not self.changes


@dataclass(frozen=True, repr=False)
class Standing:
    board: Board
    profile: str | None
    observed: int | None
    entry: Entry | None
    state: str = ''
    visible: int | None = None
    best: int | None = None
    prior: int | None = None
    prior_stamp: int | None = None
    gains: tuple[tuple[int, int | None], ...] = ()
    points: tuple[tuple[int, int | None], ...] = ()
    records: tuple[Change, ...] = ()
    marker: str = ''
    deck_changed: bool = False


@dataclass(frozen=True, repr=False)
class PlayerHistory:
    profile: str
    entry: Entry | None
    periods: tuple[tuple[Period, tuple[Standing, ...]], ...]
    origins: tuple[str, ...] = ()


def rank_text(rank):
    return f'T{rank}' if rank else '—'


def _achievement(row, arena):
    if not row.entry:
        return row.state
    rank = rank_text(row.entry.rank)
    if row.state:
        rank = f'{row.state}（末次 {rank}）'
    return f'{rank}  {row.entry.score:,}' + (' AP' if arena else '')


def _deck_text(detail):
    return '  '.join(f"{c['slot']+1}号位 {c['memberCardId'] or '—'}/{c['supportCardId'] or '—'}"
                     for c in (detail or {}).get('cards', ()))


@dataclass(frozen=True, repr=False)
class WatchAnswer:
    region: str
    arena: bool
    mode: str
    period: Period | None = None
    sections: tuple[Standing, ...] = ()
    histories: tuple[PlayerHistory, ...] = ()
    filter_label: str = ''
    status: str = 'success'
    message: str = ''
    arena_release: str = ''
    arena_source_id: str | None = None

    @property
    def text(self):
        if self.message:
            return self.message
        region = REGIONS[self.region]
        heading = {'main': '个人战绩', 'records': '变更记录', 'history': '历届战绩'}[self.mode]
        lines = [f'{region.label} {region.zone_label}  {heading} {self.filter_label}'.rstrip()]
        if self.period:
            lines.append(f'#{self.period.identity} {self.period.title}')
        for row in self.sections:
            if not row.entry:
                lines.append(f'{row.board.title}  {row.state}')
                continue
            lines.append(f'{row.board.title}  {row.entry.name or ""} ID {row.profile}  ' + _achievement(row, self.arena))
            if row.visible:
                lines.append('观测于 ' + datetime.fromtimestamp(row.visible / 1000, region.tz).strftime('%m/%d %H:%M'))
            if row.best:
                lines.append(f'最高 T{row.best}')
            if deck := _deck_text(row.entry.detail):
                lines.append(deck)
            for change in row.records:
                time = datetime.fromtimestamp(change.stamp / 1000, region.tz).strftime('%m/%d %H:%M')
                delta = ('首次观测' if change.initial else '—' if change.delta is None else f'{change.delta:+,}' if change.delta else '0')
                rank = rank_text(change.entry.rank)
                if change.crossed:
                    rank = '榜外 → ' + rank
                elif change.previous and change.previous != change.entry.rank:
                    rank = rank_text(change.previous) + ' → ' + rank
                lines.append(f'{time}  {delta}  {change.entry.score:,}  {rank}')
                if self.mode == 'records':
                    if change.changes is None:
                        lines.append('编队变化未知')
                    for before, after in change.changes or ():
                        lines.append(_deck_text({'cards': [before]}) + ' → ' + _deck_text({'cards': [after]}))
        for player in self.histories:
            lines.append(f'{player.entry.name or ""} ID {player.profile}' if player.entry else f'ID {player.profile}')
            lines.extend(player.origins)
            for period, rows in player.periods:
                lines.append(f'#{period.identity} {period.title}')
                if all(row.state == '未进前百' for row in rows):
                    lines.append('全部榜外')
                else:
                    lines.extend(f'{row.board.title}  {_achievement(row, self.arena)}' for row in rows)
        return '\n'.join(lines)


def placement(board, frame, profile):
    entry = frame.rows.get(profile) if frame else None
    state = '' if entry else '未进前百' if frame and frame.complete and profile else '暂无数据'
    return Standing(board, profile, frame.stamp if frame else None, entry, state,
                    frame.stamp if frame and entry else None)


def _deck_change(before, after):
    decks = [(item.detail or {}).get('cards', ()) for item in (before, after)]
    if not all(len(deck) == 5 for deck in decks):
        return None
    changes = []
    for i, (old, new) in enumerate(zip(*decks)):
        if old.get('slot') != i or new.get('slot') != i:
            return None
        ids = ('memberCardId', 'supportCardId')
        if any(type(slot.get(key)) is not int or slot[key] <= 0 for key in ids for slot in (old, new)):
            return None
        if any(old[key] != new[key] for key in ids):
            changes.append((old, new))
    return tuple(changes)


def _trend(points, offset, end):
    """Sample actual points only. Preserve entries/exits and reconnect unobserved gaps."""
    if len(points) < 2:
        return ()
    # Archived boards can be returned unchanged for days after close. Do not turn repeated
    # confirmations into additional play days or conceal changes recorded during aggregation.
    first_after = next((i for i, (stamp, _) in enumerate(points) if stamp >= end), len(points))
    points = [pair for i, pair in enumerate(points) if i <= first_after or pair[1] != points[i-1][1]]
    bins = {}
    selected = {0, len(points) - 1}
    for index, (stamp, rank) in enumerate(points):
        if index > 0 and (rank is None) != (points[index-1][1] is None):
            selected.update((index - 1, index))
        remaining = end - stamp
        interval = _DAY if remaining > _DAY else 7_200_000 if remaining > 21_600_000 else 1_800_000
        bins[interval, (stamp + offset) // interval] = index
    selected.update(bins.values())
    return tuple(points[i] for i in sorted(selected))


def summarize(board: Board, frames: tuple[Frame, ...], profile: str | None, period: Period, *,
              mode: str, region: str, arena: bool, score_limit=30_000_000) -> Standing:
    """Rank-only changes belong on the graph. Unknown samples never establish an exit."""
    last = frames[-1] if frames else None
    if not last or not profile:
        return placement(board, last, profile)
    end = min(period.end or last.stamp, last.stamp)
    offset = int(REGIONS[region].tz.utcoffset(None).total_seconds() * 1000)
    today = (end + offset) // _DAY
    first = (min(period.start or frames[0].stamp, end) + offset) // _DAY
    points, changes, daily = [], [], {}
    previous = visible = best = previous_score = None
    limit = score_limit if board.music_id and not arena else None
    prior = first_seen = None
    crossed = False
    gap = False
    for index, frame in enumerate(frames):
        if index and frames[index - 1].truncated:
            gap = True
            previous_score = None
            prior_day = (min(frames[index - 1].stamp, end) + offset) // _DAY
            daily.pop(prior_day, None)
            if prior_day == today - 1:
                prior = None
        item = frame.rows.get(profile)
        day = (min(frame.stamp, end) + offset) // _DAY
        # Compare each day at its last board observation, even if the player is
        # missing. Only a complete board establishes an exit for the record log.
        if day == today - 1:
            prior = frame
        comparable = item.comparison_score(limit) if item else None
        if not arena and comparable is not None and previous_score is not None and comparable < previous_score:
            comparable = None
        daily[day] = frame.stamp, comparable
        if not item:
            if frame.complete:
                crossed = True
                points.append((frame.stamp, None))
            continue
        if item.rank is not None:
            points.append((frame.stamp, item.rank))
            best = item.rank if best is None else min(best, item.rank)
            if first_seen is None and item.position is not None and item.position <= 100:
                first_seen = frame.stamp
        # Keep the last comparable score across verified exits and collection gaps.
        if previous is None:
            if mode == 'records':
                changes.append(Change(frame.stamp, item, None))
        else:
            delta = (comparable - previous_score
                     if comparable is not None and previous_score is not None else None)
            swapped = _deck_change(previous, item) if mode == 'records' and not gap else ()
            if swapped or (delta is not None and (delta > 0 or arena and delta < 0)):
                changes.append(Change(frame.stamp, item, delta, previous.rank, crossed, swapped))
        if comparable is not None:
            previous_score = comparable
        previous, visible, crossed, gap = item, frame.stamp, False, False
    if previous is None:
        return placement(board, last, profile)
    prior_at = prior.stamp if prior else None
    earlier = first_seen is not None and prior_at is not None and first_seen < prior_at
    prior_rank, marker = prior_movement(prior, profile, last.rows.get(profile), seen_before=earlier)
    gains = []
    for day in range(max(first + 1, today - 30), today + 1):
        _, left = daily.get(day - 1, (None, None))
        at, right = daily.get(day, (day * _DAY - offset, None))
        gain = (right - left if left is not None and right is not None and (arena or right >= left) else None)
        gains.append((min(at, end), gain))
    state = '榜外' if crossed else '暂无数据' if profile not in last.rows else ''

    if mode == 'main':
        changes = changes[-5:]
    return Standing(board, profile, last.stamp, previous, state, visible, best, prior_rank,
                    prior_at, tuple(gains), _trend(points, offset, end), tuple(reversed(changes)), marker,
                    any(c.changes for c in changes))
