# L3
# Input: Captured song or arena boards, their comparison windows and scoped artwork loaders.
# Output: One roster model per image, shared by HTML and Pillow.
# Pos: Rendering / Regular leaderboards.
# Effects: Bounded optional artwork reads. No ranking or player history reads.
"""A board owns its observations, positions, profiles and scale."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from time import monotonic

from PIL import Image

from ..domain.player_watch import Entry, Frame
from ..domain.ranking_changes import board_changes
from ..domain.regions import REGIONS
from .catalog_layout import card_level
from .html_sheet import HtmlSheet
from .ranking_html_assets import RARITY, artwork_time, attach, region_hours, resolve

_MARK = {1: "Red", 2: "Blue", 3: "Green", 4: "Yellow", 5: "Purple"}


def _slots(detail):
    result = {}
    for item in detail.get("cards", ()):
        slot = item.get("slot")
        if type(slot) is not int or not 0 <= slot < 5 or slot in result:
            return {}
        result[slot] = item
    return result


def _card(item, key, catalog, art):
    identity = item.get(key + "CardId")
    if type(identity) is not int or identity <= 0:
        return None
    rank = item.get(key + "Rank")
    entry = {"id": identity, "rank": rank if type(rank) is int and 0 <= rank <= 5 else None}
    card = catalog.get(identity)
    if card:
        progress = rank if key == "support" else item.get(key + "AwakeCount")
        entry.update(art=art.get(card.thumbnail_url), rarity=RARITY.get(card.rarity),
                     attr=_MARK.get(card.card_type), level=card_level(card, item.get(key + "Exp"), progress))
    return entry


def _exact(value):
    """A decimal string survives the renderer's JSON parser above JS safe integers."""
    return str(value) if value is not None and abs(value) >= 2**53 else value


def _requests(details, catalogs):
    # The HTML original uses the game's 384x512 and 512x288 thumbnails for the
    # 78x104 and 104x58 deck cells. The full illustration has another crop.
    requests = {}
    for detail in details:
        items = [(0, detail.get("favoriteMemberCardId"))]
        for pair in _slots(detail).values():
            items.extend(((0, pair.get("memberCardId")), (1, pair.get("supportCardId"))))
        for kind, identity in items:
            card = catalogs[kind].get(identity)
            if card and card.thumbnail_url:
                requests[card.thumbnail_url] = (512, 288) if kind else (384, 512)
    return requests


def _profiles(files, server, groups, load_profile):
    """Choose one valid page per profile. Never put the original URL in the template."""
    groups = dict.fromkeys(g for g in groups if g)
    if not groups or not load_profile:
        return {}
    deadline = monotonic() + artwork_time(5)

    def first(urls):
        for url in urls:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            data = load_profile(server, url, min(remaining, 2))
            if not data or len(data) > 6_000_000:
                continue
            try:
                with Image.open(BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
                    if image.width * image.height > 6_000_000 or getattr(image, "is_animated", False):
                        continue
                    image.thumbnail((612, 344), Image.Resampling.LANCZOS)
                    buffer = BytesIO()
                    image.save(buffer, "WEBP", quality=88, method=2)
                    return buffer.getvalue()
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
        return None

    with ThreadPoolExecutor(max_workers=min(5, len(groups))) as pool:
        return {g: attach(files, data) for g, data in zip(groups, pool.map(first, groups)) if data}


def _thumbnails(detail):
    return tuple((detail.get("profileCard") or {}).get("thumbnailUrls", ()))


def _identity(detail, catalogs, art):
    member, support = catalogs
    rank_exp = detail.get("rankExp")
    level = None
    if member and type(rank_exp) is int:
        curve = next(iter(member.values())).catalog.get("player_levels", ())
        level = max((v["rank"] for v in curve if v["exp"] <= rank_exp), default=None)
    slots = _slots(detail)
    cards = []
    if slots:
        for i in range(5):
            item = slots.get(i, {})
            cards.append({"member": _card(item, "member", member, art),
                          "support": _card(item, "support", support, art)})
    power = detail.get("totalPower")
    return dict(playerLevel=level, totalPower=power if type(power) is int and power > 0 else None,
                favorite=_card(detail, "favoriteMember", member, art), cards=cards)


def _changes(stats, position):
    row = stats.rows.get(position) if stats else None
    return dict(previous=row.previous if row else None, best=row.best if row else None,
                entry=row.entry if row else "", gains=[_exact(v) for v in row.gains] if row else [None] * 12)


def _clock(stats, observed):
    return dict(observed=observed, priorStamp=stats.prior_stamp if stats else None,
                endAt=stats.observed if stats else observed, step=stats.step if stats else None)


def _sheet(model, files):
    count = len(model["boards"])
    dense = len(model["positions"]) > 40
    columns = (3 if count == 3 else min(2, count)) if dense else 1
    model.update(columns=columns, dense=dense)
    width = (1584 if dense else 1680) if columns == 1 else 3200 if columns == 2 else 4816
    return HtmlSheet("cutoff", model, files, width, 1)


def _event_page(answer, boards, *, assets, load, server_label, catalogs,
                song_bands, load_profile, pages):
    event = answer.event
    ranks = answer.ranks
    files = {}
    details = [[b.player_detail(p) or {} for p in ranks] for b in boards]
    art = resolve(files, _requests((d for group in details for d in group), catalogs), load)
    profiles = _profiles(files, event.server, (_thumbnails(d) for group in details for d in group), load_profile)
    notes = list(answer.missing)
    if event.stale:
        notes.append("活动资料为旧快照")
    region = REGIONS[event.server]
    model = {
        "event": {"id": event.event_id, "title": event.title, "start": event.start_ms,
                  "end": event.end_ms, "state": answer.event_status_label, "active": event.status == "nowOn",
                  "banner": attach(files, assets.get(event.banner)) if event.banner else None},
        "region": server_label, "server": event.server, "timezone": region.zone_label, "zone": region_hours(region),
        "arena": False, "pages": pages, "filter": answer.request.dates.label if answer.request.dates else "",
        "positions": list(ranks), "selection": answer.request.target_rank, "boards": [],
        "mode": {"near": "near", "range": "list", "trend": "overview", "discrete": "detail"}[answer.request.mode],
    }
    for board, group in zip(boards, details):
        total = board is answer.total
        stats = answer.movement(board)
        song = None
        if not total:
            jacket = board.song.jacket
            song = {"id": board.song.music_id, "title": board.song.title or f"曲目 {board.song.music_id}",
                    "band": (song_bands or {}).get(str(board.song.music_id)),
                    "cover": attach(files, assets.get(jacket)) if jacket else None}
        observed = getattr(board, "observed_ms", None) or board.fetched_ms
        rows = []
        for p, detail in zip(ranks, group):
            score = board.score(p)
            rank = board.display_ranks[p - 1] if p <= len(board.display_ranks) else None
            if score == 0 and board.source in ("haneoka", "haneoka_archive"):
                notes.append("来源零值含义未确认")
            rows.append(dict(position=p, rank=rank, profileId=board.player_id(p), name=board.player_name(p) or "",
                             score=_exact(score), abnormal=bool(not total and score is not None
                                                                and score > answer.score_display_limit),
                             gap=_exact(answer.gap(board, p)), thumbnail=profiles.get(_thumbnails(detail)),
                             **_changes(stats, p), **_identity(detail, catalogs, art)))
        model["boards"].append(dict(title=song["title"] if song else "总榜", song=song, rows=rows,
                                    status=answer.board_label(board), **_clock(stats, observed)))
    model["notes"] = list(dict.fromkeys(n for n in notes if n))
    return _sheet(model, files)


def cutoff_sheets(answer, *, assets, load, server_label, display_time=None, timezone_label=None,
                  catalogs=({}, {}), song_bands=None, load_profile=None):
    boards = ((answer.total,) if answer.total else ()) + answer.boards
    visible = [b for b in boards if any(b.score(i) is not None for i in answer.ranks)]
    # Standard challenges fit on one sheet, including four full top-100 tables.
    per_page = 4 if len(answer.ranks) > 40 else max(4, 204 // len(answer.ranks))
    count = (len(visible) + per_page - 1) // per_page
    for i in range(count):
        yield _event_page(answer, visible[i * per_page:(i + 1) * per_page], assets=assets, load=load, catalogs=catalogs,
                          song_bands=song_bands, server_label=server_label, load_profile=load_profile,
                          pages=f"{i + 1}/{count}" if count > 1 else "")


def build_cutoff(answer, **options) -> HtmlSheet | None:
    return next(cutoff_sheets(answer, **options), None)


def _arena_stats(sheet, players):
    # Distinct pagination responses can describe different instants. Compare each
    # to its own observation window and never join a moving player across pages.
    grouped = {}
    for row in sheet.standings.rows:
        player = players.get(row.position)
        if row.state == "value" and player and player.profile_id and row.observed_ms and row.ap is not None:
            entries = grouped.setdefault(row.observed_ms, {})
            key = player.profile_id
            entries[key] = Entry(row.position, row.rank, row.ap, row.name) if key not in entries else None
    result = {}
    for stamp, entries in grouped.items():
        current = Frame(stamp, {key: row for key, row in entries.items() if row}, False)
        result[stamp] = board_changes(sheet.player_frames, current, sheet.region, end=sheet.end, arena=True)
    return result


def build_arena_roster(view, load, load_profile, notes):
    sheet = view.arena
    result = sheet.standings
    region = REGIONS[sheet.region]
    band = next((b.name for b in sheet.bands if b.band == result.band), view.subtitle.partition(" · ")[0])
    catalogs = sheet.card_catalogs or ({}, {})
    players = dict(sheet.players)
    details = {p: {**(a.favorite or {}), "cards": a.cards} for p, a in players.items()}
    files = {}
    requests = _requests(details.values(), catalogs)
    for player in players.values():
        if player.avatar:
            requests.setdefault(player.avatar, (260, 260))
        if player.attribute and not catalogs[0]:
            requests[player.attribute] = (68, 68)
    logo = view.rows[0].image_url if view.rows and view.rows[0].title == "赛季时间" else ""
    if logo:
        requests[logo] = (356, 184)
    art = resolve(files, requests, load)
    profiles = _profiles(files, sheet.region, (a.thumbnails for a in players.values()), load_profile)
    stats = _arena_stats(sheet, players)
    rows = []
    for row in result.rows:
        p = row.position
        player = players.get(p)
        extra = _identity(details.get(p, {}), catalogs, art)
        if player:
            extra.update(playerLevel=player.level, totalPower=player.power)
            if not extra["favorite"] and player.avatar:
                extra["favorite"] = dict(art=art.get(player.avatar), rarity=RARITY.get(player.rarity),
                                         icon=art.get(player.attribute))
        rows.append(dict(position=p, rank=row.rank, profileId=player.profile_id if player else None,
                         name=row.name or "", score=_exact(row.ap), gap=_exact(row.gap), abnormal=False,
                         thumbnail=profiles.get(player.thumbnails) if player else None,
                         **_changes(stats.get(row.observed_ms), p), **extra))
    stamps = sorted({r.observed_ms for r in result.rows if r.observed_ms})
    observed = stamps[-1] if stamps else None
    summary = _clock(stats.get(observed), observed)
    if len(stamps) > 1:
        summary["observedFrom"] = stamps[0]
        if len({s.step for s in stats.values()}) > 1:
            summary["step"] = None
        if len({s.prior_stamp for s in stats.values()}) > 1:
            summary["priorStamp"] = None
    board = dict(title=band, song=None, status="", rows=rows, **summary)
    model = {
        "arena": True, "band": result.band, "logo": art.get(logo), "pages": "", "filter": sheet.date_label,
        "event": {"id": sheet.season, "title": band, "start": sheet.start, "end": sheet.end,
                  "state": sheet.status, "active": sheet.status == "进行中", "banner": None},
        "server": sheet.region, "region": region.label, "zone": region_hours(region), "timezone": region.zone_label,
        "positions": [r.position for r in result.rows], "selection": result.target, "boards": [board],
        "mode": {"lines": "detail", "board": "list"}.get(result.view, result.view), "notes": notes,
    }
    return _sheet(model, files)
