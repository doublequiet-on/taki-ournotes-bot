# L3
# Input: A selected Arena season, injected board reader and authorized PublicSnapshots.
# Output: Current positions, measured AP trends, same-season races and season comparisons.
# Pos: Query / Arena history. No command parsing, rendering or platform dependencies.
# Effects: Foreground board reads and optional scoped local storage. No sampling.
from dataclasses import replace
from datetime import datetime, timedelta
import json
import re
from typing import Iterable

from ..domain.arena_history import ArenaPage, ArenaResult, ArenaRow, ArenaSlot, Point, SeasonComparison, Trend
from ..domain.player_watch import player_detail
from ..domain.public_queries import ArenaRequest, PublicQueryError, PublicSnapshot
from ..domain.query_cancellation import thread_cancel_event
from ..domain.regions import REGIONS
from .ranking_positions import ARENA_POSITIONS


OVERVIEW = ARENA_POSITIONS
_HOUR = 3_600_000
_DAY = 24 * _HOUR


_Frame = dict[int, ArenaSlot]
_Timeline = dict[int, _Frame]


def _page(position):
    return (position - 1) // 100 * 100 + 1


def _selection(view, positions, target):
    given = tuple(positions)
    if any(type(p) is not int or not 1 <= p <= 999_999_999 for p in given):
        raise PublicQueryError("invalid_arguments", "排名位置无效。")
    ordered = tuple(sorted(set(given)))
    if view == "overview" and not ordered:
        ordered = OVERVIEW
    elif view == "race" and not ordered:
        ordered = tuple(range(1, 11))
    elif view in ("near", "board") and 1 <= len(ordered) <= 100:
        if ordered[-1] - ordered[0] + 1 != len(ordered):
            raise PublicQueryError("invalid_arguments", "附近与榜单需要连续位置。")
    elif not (view == "lines" and 1 <= len(ordered) <= 6 or view == "seasons" and len(ordered) == 1):
        raise PublicQueryError("invalid_arguments", "榜单模式或指定位置数量无效。")
    if (target is None and view == "near") or target is not None and (
            type(target) is not int or target not in ordered or view not in ("near", "race")):
        raise PublicQueryError("invalid_arguments", "对比位置不在查询范围内。")
    return ordered


def _time_state(snapshot, data, season):
    stamp = data.get("observedAtMs")
    if (snapshot.time_kind != "source_observed" or type(stamp) is not int
            or stamp != snapshot.observed_ms or not season["startAt"] <= stamp <= season["endAt"]
            or snapshot.server_ms is not None and stamp > snapshot.server_ms):
        return None, "unknown_time"
    if snapshot.freshness == "stale" or data.get("stale"):
        return stamp, "stale"
    if snapshot.freshness != "fresh" or snapshot.server_ms is None:
        return stamp, "unknown_freshness"
    if (snapshot.source != "haneoka" or snapshot.provider != "official" or data.get("provider") != "official"
            or snapshot.normalization_version != "public/2"):
        return stamp, "unknown_source"
    return stamp, None


def _slots(data, stamp, issue):
    slots = {}
    for p, item in enumerate(data["rows"], data["start"]):
        if item["position"] != p:
            raise PublicQueryError("invalid_source", "榜单响应位置不一致。")
        key = item.get("profileId")
        if not key or not re.fullmatch(r"[1-9][0-9]{0,18}", key):
            key = None
        row = ArenaRow(p, item.get("rank"), item.get("name") or None, item.get("point"),
                       stamp, issue or item["pointState"])
        cards = tuple((c['slot'], c['memberCardId'], c['supportCardId'])
                      for c in player_detail(item)['cards']) if key and p <= 100 and not issue else ()
        slots[p] = ArenaSlot(row, key, cards)
    return slots


def _conflict(p, stamp):
    return ArenaSlot(ArenaRow(p, observed_ms=stamp, state="conflict"), None)


def _capture(snapshot, region, band, catalog, expected=None):
    data = json.loads(snapshot.body)
    season = catalog.get(str(data.get("seasonId")))
    first = data.get("start")
    if (snapshot.game_region != region or data.get("region") != region or str(data.get("bandId")) != str(band)
            or not season or type(first) is not int or first < 1 or _page(first) != first
            or data.get("end") != first + 99 or "rows" not in data
            or expected is not None and (first, season["seasonId"]) != expected):
        if expected is not None:
            raise PublicQueryError("invalid_source", "榜单来源或位置窗口不一致。")
        return None
    stamp, issue = _time_state(snapshot, data, season)
    slots = _slots(data, stamp, issue)
    return season["seasonId"], first, stamp, issue, slots


def _merge(pages, seasons, positions, race):
    timelines = {s["seasonId"]: {} for s in seasons}
    seen_ids = {}
    for page in pages:
        first, stamp = page.first, page.observed_ms
        timeline = timelines[page.season_id]
        frame = timeline.setdefault(stamp, {})
        slots = {s.row.position: s for s in page.slots}
        if not race:
            slots = {p: slots.get(p, ArenaSlot(ArenaRow(p, observed_ms=stamp, state="absent"), None))
                     for p in positions if _page(p) == first}
        if page.snapshot_id:
            key = (page.season_id, first, page.snapshot_id)
            earlier = seen_ids.setdefault(key, stamp)
            if earlier != stamp:
                for p in slots.keys() | {p for p in timeline[earlier] if _page(p) == first}:
                    timeline[earlier][p] = _conflict(p, earlier)
                    frame[p] = _conflict(p, stamp)
                continue
        for p, slot in slots.items():
            frame[p] = slot if frame.get(p, slot) == slot else _conflict(p, stamp)
    return {sid: dict(sorted(timeline.items())) for sid, timeline in timelines.items()}


def _day_start(stamp, region):
    """Cover the previous local calendar day as well as rolling AP changes."""
    local = datetime.fromtimestamp(stamp/1000, REGIONS[region].tz)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return int((midnight-timedelta(days=1)).timestamp())*1000


def _collect(source, region, band, seasons, positions, history, view, start_ms, end_ms, duration_ms,
             store, capture, prefetched):
    race = view == "race"
    current = seasons[0]["seasonId"]
    catalog = {str(s["seasonId"]): s for s in seasons}
    live, errors, pages = {}, [], []
    for snapshot in history:
        if store is not None:
            raise PublicQueryError("invalid_arguments", "不能向会话历史库混入外部快照。")
        item = _capture(snapshot, region, band, catalog)
        if item is not None:
            sid, first, stamp, issue, slots = item
            if stamp is not None and issue is None:
                pages.append(ArenaPage(sid, first, stamp, snapshot.snapshot_id, tuple(slots.values())))
    if end_ms is None:
        starts = sorted({_page(p) for p in positions})
        requests = [ArenaRequest(region=region, band=band, mode="榜单", first=p, last=p+99) for p in starts]
        batch = getattr(source, 'board_pages', None)
        if prefetched is None and batch is not None and len(requests) > 1:
            prefetched = batch(requests, current)
        for request in requests:
            first = request.first
            stop = thread_cancel_event.get()
            if stop is not None and stop.is_set():
                raise PublicQueryError("data_unavailable", "本次查询已取消。")
            try:
                snapshot = source.board(request, current) if prefetched is None else prefetched.get((band, first))
                if snapshot is None:
                    raise PublicQueryError("data_unavailable", "未取得请求的榜页。")
                if isinstance(snapshot, PublicQueryError):
                    raise snapshot
                _, _, stamp, issue, slots = _capture(snapshot, region, band, catalog, (first, current))
            except PublicQueryError as exc:
                errors.append((first, exc.status))
                continue
            if capture and (not race or issue is None):
                capture(snapshot, positions)
            for p in positions:
                if _page(p) == first and (p in slots or not race):
                    live[p] = slots.get(p, ArenaSlot(ArenaRow(p, observed_ms=stamp, state="absent"), None))
            if issue is None:
                pages.append(ArenaPage(current, first, stamp, snapshot.snapshot_id, tuple(slots.values())))
    stop = thread_cancel_event.get()
    if stop is not None and stop.is_set():
        raise PublicQueryError("data_unavailable", "本次查询已取消。")
    if race and live and live[1].row.state == "stale":
        end_ms = live[1].row.observed_ms
        start_ms = max(seasons[0]["startAt"], end_ms - duration_ms)
    if store is not None and (pages or end_ms is not None):
        if end_ms is None and view in ("overview", "race", "near", "board"):
            end_ms = max(page.observed_ms for page in pages)
            first_ms = min(page.observed_ms for page in pages)
            start_ms = max(seasons[0]["startAt"], first_ms-duration_ms if race else _day_start(first_ms, region))
        try:
            pages = store.exchange(region, band, seasons, positions, pages, race=race,
                                   start_ms=start_ms, end_ms=end_ms)
        except PublicQueryError as exc:
            errors.append((0, exc.status))
    timelines = _merge(pages, seasons, positions, race)
    for p, slot in live.items():
        merged = timelines[current].get(slot.row.observed_ms, {}).get(p)
        if merged is not None and merged.row.state == "conflict":
            live[p] = merged
    return live, timelines, tuple(errors)


def _difference(value, reference):
    return None if value is None or reference is None else value - reference


def _gap(slot, reference):
    if reference is None or slot.row.position == reference.row.position or slot.row.observed_ms != reference.row.observed_ms:
        return None
    return _difference(slot.score, reference.score)


def _series(kind, season, position, start, end, samples, max_gap):
    points = []
    last = None
    for stamp, value in samples:
        if end is None or not start <= stamp <= end:
            continue
        if value is None:
            last = None
            continue
        separate = last is None or max_gap is None or stamp - last > max_gap
        points.append(Point(stamp, value, separate, stamp - season["startAt"]))
        last = stamp
    return Trend(kind, position, season["seasonId"], start, end, tuple(points))


def _scores(timeline: _Timeline, position):
    for stamp, frame in timeline.items():
        if position in frame:
            yield stamp, frame[position].score


def _fixed(positions, live, season, timeline, view, target, max_gap, region):
    rows, trends = [], []
    for i, p in enumerate(positions):
        slot = live.get(p)
        if slot is None:
            rows.append(ArenaRow(p))
            continue
        ref = live.get(target) if target is not None else live.get(positions[i-1]) if i else None
        end = slot.row.observed_ms
        old = {}
        if end is not None and slot.score is not None:
            for span in (_HOUR, _DAY):
                prev = timeline.get(end - span, {}).get(p)
                if prev is not None:
                    old[span] = _difference(slot.score, prev.score)
        rows.append(replace(slot.row, gap=_gap(slot, ref), delta_1h=old.get(_HOUR), delta_24h=old.get(_DAY)))

    if view != "seasons":
        start = season["startAt"]
        for kind in (("season", "day") if view == "lines" else ("day",)):
            for row in rows:
                begin = (max(start, _day_start(row.observed_ms, region))
                         if kind == "day" and row.observed_ms is not None else start)
                samples = _scores(timeline, row.position)
                trends.append(_series(kind, season, row.position, begin, row.observed_ms, samples, max_gap))
    return tuple(rows), tuple(trends)


def _cross_season(seasons, timelines, current, max_gap):
    p = current.position
    chosen = seasons[0]
    anchor = current.observed_ms if current.state == "value" else None
    elapsed = anchor - chosen["startAt"] if anchor is not None else None
    table, trends = [], []
    for season in seasons:
        sid, start, end = season["seasonId"], season["startAt"], season["endAt"]
        samples = dict(_scores(timelines[sid], p))
        through = current.observed_ms if season is chosen else end
        trend = _series("comparison", season, p, start, through, samples.items(), max_gap)
        if season is not chosen and not trend.points:
            continue
        last = trend.points[-1] if trend.points else None
        same = start + elapsed if elapsed is not None else None
        ap = samples.get(same)
        table.append(SeasonComparison(sid, start, end, same if ap is not None else None, ap,
                                      _difference(ap, current.ap) if season is not chosen else None,
                                      last.observed_ms if last else None, last.ap if last else None))
        trends.append(trend)
    return tuple(table), tuple(trends)


def _players(frame):
    found = {}
    for slot in frame.values():
        if slot.profile is not None:
            found[slot.profile] = None if slot.profile in found else slot
    return found


def _race(result, season, timeline, live, begin, end, duration, target, max_gap):
    historical_only = False
    if end is None:
        if not live:
            return replace(result, status="data_unavailable")
        current = live[1].row
        end = current.observed_ms
        if current.state == "stale":
            historical_only = True
            begin = end - duration
            end = next((t for t in reversed(timeline) if begin <= t <= current.observed_ms
                        and any(p <= 10 and slot.score is not None for p, slot in timeline[t].items())), None)
        elif current.state not in ("value", "source_zero", "null", "missing"):
            end = None
        else:
            begin = end - duration
        if end is None or not timeline.get(end):
            rows = tuple(ArenaRow(p, observed_ms=slot.row.observed_ms, state=slot.row.state)
                         for p, slot in live.items())
            return replace(result, rows=rows, status="data_unavailable")
    finish = timeline.get(end, {})
    if not any(p <= 10 and slot.row.state != "conflict" for p, slot in finish.items()):
        return replace(result, status="no_history")
    frames = {t: _players(f) for t, f in timeline.items() if begin <= t <= end}
    rows, trends = [], []
    for p in range(1, 11):
        slot = finish.get(p)
        if slot is None:
            continue
        identity = slot.profile if frames[end].get(slot.profile) == slot else None
        samples = []
        for stamp, players in frames.items():
            match = slot if stamp == end else players.get(identity)
            samples.append((stamp, match.score if match else None))
        trends.append(_series("race", season, p, begin, end, samples, max_gap))
        if historical_only:
            rows.append(ArenaRow(p, name=slot.row.name, observed_ms=end, state="stale"))
            continue
        initial = frames.get(begin, {}).get(identity)
        start_ap = initial.score if initial else None
        entry = "missing_start" if start_ap is None else "new" if initial.row.position > 10 else None
        gap = _gap(slot, finish.get(target if target is not None else p - 1))
        rows.append(replace(slot.row, ap=slot.score, gap=gap, start_ap=start_ap,
                            net=_difference(slot.score, start_ap), entry=entry))
    if historical_only:
        first = min(point.observed_ms for trend in trends for point in trend.points)
        return replace(result, rows=tuple(rows), trends=tuple(trends), status="partial",
                       start_ms=first if first < end else None, end_ms=end)
    nets = [r.net for r in rows if r.net is not None]
    ranked = tuple(replace(r, net_rank=1 + sum(n > r.net for n in nets)) if r.net is not None else r
                   for r in rows)
    status = "success" if len(nets) == len(rows) else "partial" if nets or result.errors else "no_history"
    return replace(result, rows=ranked, status=status, trends=tuple(trends),
                   start_ms=begin if any(s.score is not None for s in timeline.get(begin, {}).values()) else None,
                   end_ms=end)


def _in_minute(timeline, minute):
    """A clock argument selects one minute. Preserve the actual observation time."""
    return next((t for t in reversed(timeline) if minute <= t < minute + 60_000
                 and any(p <= 10 and slot.score is not None for p, slot in timeline[t].items())), minute)


def read_arena(source, *, region, band, season, view="overview", positions=(), target=None,
               seasons=(), history: Iterable[PublicSnapshot] = (), duration_ms=_HOUR,
               start_ms=None, end_ms=None, max_gap_ms=None, store=None, capture=None, prefetched=None,
               minute_window=False) -> ArenaResult:
    selected = _selection(view, positions, target)
    explicit = start_ms is not None or end_ms is not None
    if (region not in ("jp", "tw", "kr", "en") or type(band) is not int
            or not any(league["bandId"] == band for league in season["leagues"])):
        raise PublicQueryError("invalid_arguments", "区服或赛季乐队无效。")
    if (type(duration_ms) is not int or duration_ms <= 0
            or max_gap_ms is not None and (type(max_gap_ms) is not int or max_gap_ms <= 0)
            or explicit and (view != "race" or type(start_ms) is not int or type(end_ms) is not int
                             or not season["startAt"] <= start_ms < end_ms <= season["endAt"])):
        raise PublicQueryError("invalid_arguments", "时段无效或超出赛季。")
    scoped = (season,)
    sid = season["seasonId"]
    if view == "seasons":
        previous = {s["seasonId"]: s for s in seasons if s["seasonId"] != sid
                    and s["endAt"] < season["startAt"] and any(l["bandId"] == band for l in s["leagues"])}
        scoped += tuple(sorted(previous.values(), key=lambda s: s["startAt"], reverse=True)[:2])
    through = min(season["endAt"], end_ms + 59_999) if explicit and minute_window else end_ms
    live, timelines, errors = _collect(source, region, band, scoped, selected, history, view,
                                       start_ms, through, duration_ms, store, capture, prefetched)
    timeline = timelines[sid]
    result = ArenaResult(view, region, band, sid, "success", target=target, errors=errors)
    if errors and not live:
        status = "not_found" if all(code == "not_found" for _, code in errors) else "data_unavailable"
        return replace(result, status=status)
    if view == "race":
        if explicit and minute_window:
            start_ms = _in_minute(timeline, start_ms)
            end_ms = _in_minute(timeline, end_ms)
        return _race(result, season, timeline, live, start_ms, end_ms, duration_ms, target, max_gap_ms)
    rows, trends = _fixed(selected, live, season, timeline, view, target, max_gap_ms, region)
    if view == "seasons":
        comparisons, trends = _cross_season(scoped, timelines, rows[0], max_gap_ms)
        result = replace(result, comparisons=comparisons)
    times = {row.observed_ms for row in rows}
    end = next(iter(times)) if len(times) == 1 else None
    status = "success"
    if errors or any(row.state not in ("value", "source_zero") for row in rows):
        status = "partial"
    elif view not in ("near", "board") and trends and len(result.comparisons) < 2 and not any(t.has_history for t in trends):
        status = "no_history"
    return replace(result, status=status, rows=rows, trends=trends, end_ms=end)
