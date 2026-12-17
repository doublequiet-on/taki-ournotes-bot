"""Assemble the HTML arena board from the already captured public view."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from time import monotonic

from PIL import Image

from ..domain.regions import REGIONS
from .arena_panels import WIDTH, arena_panel
from .html_sheet import HtmlSheet
from .ranking_html_assets import RARITY, attach, region_hours, resolve


def _folios(sheet, allowed, load_profile, files):
    if not allowed or not load_profile:
        return {}
    pending = [(p, a.thumbnails) for p, a in sheet.players if a.thumbnails]
    if not pending:
        return {}
    deadline = monotonic() + 5

    def first(item):
        position, urls = item
        for url in urls:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            data = load_profile(sheet.region, url, min(remaining, 2))
            if not data or len(data) > 6_000_000:
                continue
            try:
                with Image.open(BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
                    if image.width * image.height > 6_000_000 or getattr(image, "is_animated", False):
                        continue
                    image.load()
                    return position, data
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
        return position, None

    with ThreadPoolExecutor(max_workers=min(5, len(pending))) as pool:
        return {p: attach(files, data) for p, data in pool.map(first, pending) if data}


def _notices(view, result):
    notes = []
    for row in view.rows:
        if row.title == "部分取数失败":
            notes.extend(row.body)
        if row.title == "未取得可信的结束榜":
            notes.append(row.title)
    states = {"source_zero": "来源零值，含义未确认", "stale": "旧快照", "unknown_time": "观测时间未知",
              "conflict": "来源冲突", "unknown_source": "来源未确认", "unknown_freshness": "新鲜度未知"}
    for state, message in states.items():
        affected = [f"T{r.position}" for r in result.rows if r.state == state]
        if affected:
            notes.append(message if len(affected) == len(result.rows) else message + "　" + " / ".join(affected))
    return notes


def _plots(view, mode):
    plots = [row.plot for row in view.rows if row.plot]
    if (mode == "single" and len(plots) > 1 and all(p.lines == plots[-1].lines for p in plots[:-1])
            and all(len(line.points) <= 1 for line in plots[-1].lines)):
        plots = plots[-1:]
    # A plot is a captured set of observations, including explicit breaks.
    # No resampling, time rounding or player matching in the browser.
    return [{"day": plot.title.startswith("近"), "start": plot.start_ms, "end": plot.end_ms,
             "lines": [{"name": line.label, "strong": line.highlight,
                        "points": [list(point) for point in line.points]} for line in plot.lines]}
            for plot in plots]


def build_arena_rank(view, load, load_profile) -> HtmlSheet:
    sheet = view.arena
    result = sheet.standings
    panel = arena_panel(sheet)
    if panel is not None:
        files = {}
        if panel['panel'] == 'race':
            players = dict(sheet.players)
            requests = {url: size for player in players.values()
                        for url, size in ((player.avatar, (260, 260)), (player.attribute, (68, 68))) if url}
            paths = resolve(files, requests, load)
            for row in panel['rows']:
                player = players.get(row['position'])
                if player:
                    row.update(avatar=paths.get(player.avatar), rarity=RARITY.get(player.rarity),
                               attr=paths.get(player.attribute))
        return HtmlSheet('arena-rank', panel, files, WIDTH, 1)
    region = REGIONS[sheet.region]
    mode = {"overview": "marks", "seasons": "history"}.get(result.view, result.view)
    if mode == "lines" and len(result.rows) == 1:
        mode = "single"
    instant = mode == "race" and result.start_ms is None and not any(t.has_history for t in result.trends)
    band = next((b.name for b in sheet.bands if b.band == result.band), view.subtitle.partition(" · ")[0])
    files = {}
    show_card = mode in ("marks", "single", "lines")
    folios = _folios(sheet, show_card, load_profile, files)
    # A stale race may have real older points but no trustworthy final table.
    eligible = {r.position for r in result.rows if mode != "race" or
                (result.end_ms is not None and r.observed_ms == result.end_ms
                 and r.state in ("value", "source_zero", "null", "missing"))}
    players = {p: a for p, a in sheet.players if p in eligible and mode != "history"}
    requests = {url: size for a in players.values()
                for url, size in ((a.avatar, (260, 260)), (a.attribute, (68, 68))) if url}
    paths = resolve(files, requests, load)
    rows = []
    for r in result.rows:
        p = r.position
        row = {"position": p, "rank": r.rank, "name": r.name, "point": r.ap,
               "hour": r.delta_1h, "day": r.delta_24h, "gap": r.gap,
               "start": r.start_ap, "net": r.net, "gainRank": r.net_rank,
               "new": r.entry == "new", "show": p in eligible}
        if p in players:
            a = players[p]
            row.update(profileId=a.profile_id, playerLevel=a.level, totalPower=a.power,
                       avatar=paths.get(a.avatar), rarity=RARITY.get(a.rarity),
                       attr=paths.get(a.attribute), folio=folios.get(p))
        rows.append(row)
    model = {
        "region": region.label, "zone": region_hours(region), "band": band,
        "logo": ("assets/" + ("" if region.catalog == "jp" else "intl-")
                 + f"logo-{result.band}.png") if result.band in range(1, 6) else None,
        "season": {"id": sheet.season, "start": sheet.start, "end": sheet.end},
        "view": mode, "rows": rows, "target": result.target, "instant": instant,
        "from": result.start_ms, "to": result.end_ms,
        "seasons": [{"id": s.season_id, "start": s.start_ms, "end": s.end_ms,
                     "same": s.same_ap, "sync": s.same_ms, "gap": s.gap, "last": s.last_ap}
                    for s in result.comparisons],
        "plots": _plots(view, mode), "notes": _notices(view, result),
    }
    return HtmlSheet("arena-rank", model, files, 500, 3)
