# L3
# Input: A captured WatchAnswer, same-repository assets and the configured renderer.
# Output: Complete image pages paired with their own text fallbacks.
# Pos: Application / Personal ranking media.
# Effects: Reads trusted artwork and same-region public thumbnails, never stores a player image.
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

from PIL import Image

from ..data import Card, SupportCard
from ..rendering.event_cutoff_visuals import load_artwork
from ..rendering.player_watch import build_watch, paginate, periods, profiles
from ..sources.haneoka.arena_profiles import profile_pages, profile_thumbnail
from ..sources.haneoka.ranking_art import cards_for


def _thumbnails(answer):
    urls = tuple(dict.fromkeys(urls[0] for detail in profiles(answer)
                               if (urls := profile_pages(answer.region, detail.get('profileCard')))))

    def read(url):
        data = profile_thumbnail(answer.region, url, 3)
        if data:
            try:
                with Image.open(BytesIO(data), formats=('WEBP', 'PNG', 'JPEG')) as image:
                    if image.width * image.height <= 8_000_000 and not getattr(image, 'is_animated', False):
                        image.load()
                        return data
            except (OSError, ValueError, Image.DecompressionBombError):
                return None
        return None

    if not urls:
        return {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(zip(urls, pool.map(read, urls)))


def render_watch(answer, repository, *, load, capture):
    if not capture:
        from ..rendering.watch_pillow import render as capture
    snapshot = getattr(repository, 'capture_catalog', None)
    saved = snapshot().source_snapshot if snapshot else None
    records = cards_for(saved, answer.region)
    catalogs = tuple({key: cls(**value) for key, value in values.items()}
                     for cls, values in zip((Card, SupportCard), records))
    pages = tuple(paginate(answer))
    thumbnails = _thumbnails(answer)
    for index, page in enumerate(pages, 1):
        assets = {}
        try:
            for period, rows in periods(page):
                urls = tuple(dict.fromkeys(url for url in (period.art, *(row.board.art for row in rows))
                                           if url and url not in assets))
                if urls:
                    assets.update(load_artwork(repository.event_cutoffs, period, urls))
            sheet = build_watch(page, catalogs=catalogs, assets=assets, load=load, thumbnails=thumbnails,
                                page=index, pages=len(pages))
            yield page.text, capture(sheet)
        finally:
            for asset in assets.values():
                if asset is not None:
                    asset.close()
