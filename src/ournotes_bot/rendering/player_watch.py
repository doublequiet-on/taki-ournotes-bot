# L3
# Input: Completed personal standings and authenticated, request-local artwork.
# Output: Paginated chart models shared by HTML and Pillow.
# Pos: Rendering / Player standings, changes and past seasons.
# Effects: Resolves only supplied media, no ranking or history requests.
from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from ..domain.query_images import MAX_IMAGE_EDGE
from ..domain.regions import REGIONS
from .cutoff_html import _card, _exact, _requests, _slots
from .html_sheet import HtmlSheet
from .ranking_html_assets import attach, region_hours, resolve


def _chunks(items, height, limit):
    current, size = [], 0
    for item in items:
        need = height(item)
        if current and size + need > limit:
            yield tuple(current)
            current, size = [], 0
        current.append(item)
        size += need
    if current:
        yield tuple(current)


def _record_height(record):
    if record.initial:
        return 228
    count = len(record.changes or ())
    return 95 if not count else 244 if count <= 3 else 480


def _period_height(pair):
    _, rows = pair
    return 155 if all(r.state == '未进前百' for r in rows) else 120 + 100 * len(rows)


def paginate(answer, *, limit=MAX_IMAGE_EDGE - 1400):
    """Keep a player together whenever possible. Continue a single oversized player with a repeated header."""
    if answer.histories:
        def height(h):
            return 265 + sum(map(_period_height, h.periods))
        for players in _chunks(answer.histories, height, limit):
            if len(players) == 1 and height(players[0]) > limit:
                for part in _chunks(players[0].periods, _period_height, limit - 265):
                    yield replace(answer, histories=(replace(players[0], periods=part),))
            else:
                yield replace(answer, histories=players)
    elif answer.mode == 'records':
        def height(row):
            return 490 + sum(map(_record_height, row.records))
        for rows in _chunks(answer.sections, height, limit):
            if len(rows) == 1 and height(rows[0]) > limit:
                for part in _chunks(rows[0].records, _record_height, limit - 490):
                    yield replace(answer, sections=(replace(rows[0], records=part),))
            else:
                yield replace(answer, sections=rows)
    else:
        yield answer


def periods(answer):
    """One copy of each period's verified artwork references, even on a multi-player history."""
    if answer.period:
        yield answer.period, answer.sections
    seen = set()
    for player in answer.histories:
        for period, rows in player.periods:
            if period.identity not in seen:
                seen.add(period.identity)
                yield period, rows


def profiles(answer):
    for row in (*answer.sections, *answer.histories):
        if row.entry and row.entry.detail:
            yield row.entry.detail


def _decks(answer):
    for item in profiles(answer):
        yield {'favoriteMemberCardId': item.get('favoriteMemberCardId')} if answer.histories else item
    if answer.mode == 'records':
        for row in answer.sections:
            for record in row.records:
                if record.initial:
                    yield record.entry.detail or {}
                for before, after in record.changes or ():
                    yield {'cards': [before]}
                    yield {'cards': [after]}


def build_watch(answer, *, catalogs, assets, load, thumbnails, page=1, pages=1):
    region = REGIONS[answer.region]
    now = datetime.now(region.tz)
    files = {}
    art = resolve(files, _requests(_decks(answer), catalogs), load)
    covers = {url: attach(files, image) for url, image in assets.items()}
    member, support = catalogs

    def cards(pair):
        return {'member': _card(pair, 'member', member, art),
                'support': _card(pair, 'support', support, art)}

    def deck(detail):
        slots = _slots(detail)
        return [cards(slots.get(i, {})) for i in range(5)] if slots else []

    def player(profile, entry):
        detail = (entry.detail or {}) if entry else {}
        level = None
        if member and type(exp := detail.get('rankExp')) is int:
            curve = next(iter(member.values())).catalog.get('player_levels', ())
            level = max((v['rank'] for v in curve if v['exp'] <= exp), default=None)
        links = (detail.get('profileCard') or {}).get('thumbnailUrls', ())
        thumb = next((thumbnails[url] for url in links if thumbnails.get(url)), None)
        return {'id': profile, 'name': entry.name if entry else '', 'level': level,
                'power': detail.get('totalPower') or None, 'thumbnail': attach(files, thumb),
                'favorite': _card(detail, 'favoriteMember', member, art),
                'cards': [] if answer.histories else deck(detail)}

    def event(period):
        return {'id': period.identity, 'title': period.title, 'start': period.start, 'end': period.end,
                'banner': covers.get(period.art)}

    def standing(row):
        return {'title': row.board.title, 'music': row.board.music_id, 'cover': covers.get(row.board.art),
                'band': row.board.band, 'rank': row.entry.rank if row.entry else None, 'state': row.state,
                'score': _exact(row.entry.score) if row.entry else None}

    def record(item, show_initial):
        return {'stamp': item.stamp, 'delta': _exact(item.delta), 'score': _exact(item.entry.score),
                'rank': item.entry.rank, 'previous': item.previous, 'crossed': item.crossed,
                'first': item.initial, 'initial': deck(item.entry.detail or {}) if item.initial and show_initial else [],
                'changes': None if item.changes is None else [
                    {'slot': a['slot'] + 1, 'before': cards(a), 'after': cards(b),
                     'member': a['memberCardId'] != b['memberCardId'],
                     'support': a['supportCardId'] != b['supportCardId']} for a, b in item.changes]}

    def section(row):
        changed = row.deck_changed
        return {**standing(row), 'player': player(row.profile, row.entry) if row.entry else None,
                'visible': row.visible, 'observed': row.observed, 'best': row.best, 'prior': row.prior,
                'marker': row.marker,
                'priorStamp': row.prior_stamp, 'gains': [(at, _exact(v)) for at, v in row.gains],
                'points': row.points, 'records': [record(item, changed) for item in row.records]}

    def past(period, rows):
        return {**event(period), 'rows': [standing(row) for row in rows],
                'outside': all(row.state == '未进前百' for row in rows)}

    model = {'mode': 'watch', 'kind': answer.mode, 'arena': answer.arena,
             'region': region.label, 'zone': region_hours(region), 'timezone': region.zone_label,
             'positions': [], 'year': now.year, 'now': int(now.timestamp() * 1000),
             'filter': answer.filter_label, 'pages': f'{page}/{pages}' if pages > 1 else '',
             'event': event(answer.period) if answer.period else None,
             'sections': [section(row) for row in answer.sections],
             'histories': [{'player': player(h.profile, h.entry), 'origins': h.origins,
                            'periods': [past(period, rows) for period, rows in h.periods]} for h in answer.histories]}
    return HtmlSheet('cutoff', model, files, 1680, 1)
