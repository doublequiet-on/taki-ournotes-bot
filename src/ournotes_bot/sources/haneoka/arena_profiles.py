# L3
# Input: A validated foreground page, a captured regional catalog and the requested positions.
# Output: Public display data and optional same-region profile thumbnails.
# Pos: Sources / Haneoka Arena ranking artwork.
# Effects: Anonymous thumbnail reads only when explicitly called. No player or image storage.
import asyncio
import json
import re
from dataclasses import replace

from ...domain.arena_history import ArenaPlayer
from ...domain.player_watch import Entry, player_detail
from ..errors import ChartDataError
from .catalog_assets import asset_url, attribute_url
from .transport import ORIGIN, public_get, public_proxy_options

_HOSTS = {
    'tw': 'l14-prod-hk-patch-sirius.gamerfusiontech.com',
    'en': 'l14-prod-sg-patch-sirius.bilibiligame.net',
    'kr': 'l14-prod-sg-patch-sirius.bilibiligame.net',
}
_LIMIT = 4_000_000


def _allowed(region, url):
    if not isinstance(url, str):
        return False
    if region == 'jp':
        return bool(re.fullmatch(r'/api/v1/game/records/jp/cards/[1-9][0-9]{0,18}_[A-Za-z0-9_.-]{1,200}', url))
    return (region in _HOSTS and url.startswith('https://' + _HOSTS[region] + '/')
            and bool(re.fullmatch(r'https://[a-z0-9.-]+/(?:[A-Za-z0-9_-]+/){1,12}[A-Za-z0-9_-][A-Za-z0-9_.-]{1,200}', url)))


def profile_pages(region, profile):
    if not isinstance(profile, dict):
        return ()
    candidates = []
    for name in ('thumbnailUrls', 'pages'):
        items = profile.get(name)
        if not isinstance(items, list) or len(items) > 10:
            continue
        for item in items:
            url = item.get('imageUrl') if isinstance(item, dict) and name == 'pages' else item
            if _allowed(region, url) and url not in candidates:
                candidates.append(url)
    return tuple(candidates)


def ranking_profile_pages(region, rows):
    return tuple(profile_pages(region, (row or {}).get('profileCard')) for row in rows)


def with_ranking_profiles(board, pages):
    """Project allowed same-row thumbnails onto a reply, never a stored ranking."""
    if not pages or len(pages) != len(board.scores) or len(pages) != len(board.player_details):
        return board
    details = tuple(
        dict(detail or {}, profileCard={'name': None, 'slot': None, 'thumbnailUrls': list(urls)})
        if urls and board.player_id(position) else detail
        for position, (detail, urls) in enumerate(zip(board.player_details, pages), 1)
    )
    return replace(board, player_details=details)


def _positive(n):
    return n if type(n) is int and 0 < n < 2**53 else None


def arena_entry(region, row, position):
    """Normalize only the same response row. Profile images stay request-local."""
    from ..moenotes_events import player_identity
    profile, name = player_identity(row.get('profileId'), row.get('name'))
    if not profile or type(row.get('point')) is not int or row['point'] <= 0:
        return None
    detail = player_detail(row)
    pages = profile_pages(region, row.get('profileCard'))
    if pages:
        detail['profileCard'] = {'name': None, 'slot': None, 'thumbnailUrls': list(pages)}
    return Entry(position, row.get('rank'), row['point'], name, detail)


def arena_players(page, positions, saved, include_card):
    region = page.game_region
    server = 'jp' if region == 'jp' else 'intl'
    catalog = (saved or {}).get('documents', {}).get(server, {})
    release = (saved or {}).get('identities', {}).get(server, {}).get('releaseId', '')
    ranks = catalog.get('progression', {}).get('playerRanks', ())
    for row in json.loads(page.body)['rows']:
        if row['position'] not in positions:
            continue
        key = row.get('profileId')
        if not key or not re.fullmatch(r'[1-9][0-9]{0,18}', key):
            key = None
        exp = row.get('rankExp')
        level = None
        if type(exp) is int and 0 <= exp < 2**53:
            level = max((r['rank'] for r in ranks if r['exp'] <= exp), default=None)
        favorite = _positive(row.get('favoriteMemberCardId'))
        card = catalog.get('cards', {}).get(str(favorite)) if favorite else None
        avatar = attribute = ''
        rarity = None
        if card and card.get('cardId') == favorite and release:
            path = card.get('images', {}).get('thumbnail')
            if isinstance(path, str) and path.startswith(f'/assets/{server}/'):
                avatar = asset_url(path, release)
                rarity = card['rarity']
                attribute = attribute_url(catalog.get('ui-marks', {}), card['cardType'], release, server)
        images = profile_pages(region, row.get('profileCard')) if include_card else ()
        detail = player_detail(row)
        slots = tuple(detail.pop('cards'))
        yield row['position'], ArenaPlayer(key, _positive(level), _positive(row.get('totalPower')),
                                          avatar, rarity, attribute, images, slots, detail)


def profile_thumbnail(region, url, timeout):
    """JP uses the saved Haneoka image, other regions use their public game CDN."""
    if not _allowed(region, url):
        return None
    if region == 'jp':
        try:
            raw, headers = public_get(ORIGIN + url, _LIMIT, timeout)
        except (ChartDataError, OSError):
            return None
        return raw if headers.get('content-type', '').lower().startswith('image/') else None

    import aiohttp

    async def get():
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout), trust_env=False,
                                         cookie_jar=aiohttp.DummyCookieJar()) as client:
            async with client.get(url, allow_redirects=False, **public_proxy_options()) as res:
                if res.status != 200 or not res.content_type.startswith('image/'):
                    return None
                data = bytearray()
                async for chunk in res.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > _LIMIT:
                        return None
                return bytes(data)

    try:
        return asyncio.run(get())
    except (aiohttp.ClientError, OSError, ChartDataError, asyncio.TimeoutError):
        return None
