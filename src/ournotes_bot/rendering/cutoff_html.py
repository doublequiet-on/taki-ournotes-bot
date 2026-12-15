"""Event totals and individual song rows, including their original deck slots."""
from ..domain.regions import REGIONS
from .catalog_layout import card_level
from .html_sheet import HtmlSheet
from .ranking_html_assets import RARITY, attach, region_hours, resolve

_MARK = {1: "Red", 2: "Blue", 3: "Green", 4: "Yellow", 5: "Purple"}


def _slots(detail):
    result = {}
    for item in detail.get("cards", ()):
        slot = item.get("slot")
        if type(slot) is not int or not 0 <= slot < 5 or slot in result:
            return {}
        result[slot] = item
    return result


def _status(answer, board):
    if not any(v is not None for v in board.scores):
        return "暂时无法获取"
    if getattr(board, "stale", False) or getattr(board, "freshness", "") == "stale":
        return "旧快照"
    if answer.historical:
        return "本地历史"
    if board.quality != "valid":
        return board.status
    return ""


def _plots(answer, plots):
    output = []
    for plot in plots:
        whole = plot.title.startswith("本期")
        if (answer.request.mode == "discrete" and len(plots) == 1
                and plot.start_ms is not None and plot.end_ms is not None
                and plot.end_ms - plot.start_ms < 86400000 and plot.start_ms == answer.event.start_ms):
            whole = True
        output.append({"whole": whole, "start": plot.start_ms, "end": plot.end_ms,
                       "lines": [{"position": int(line.label[1:]), "points": [list(p) for p in line.points]}
                                 for line in plot.lines]})
    return output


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


def _row(answer, board, position, detail, changes, catalogs, art):
    member, support = catalogs
    score = board.score(position)
    rank = board.display_ranks[position - 1] if position <= len(board.display_ranks) else None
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
    hour, day = changes.get(position, (None, None))
    power = detail.get("totalPower")
    return {
        "position": position, "rank": rank, "name": board.player_name(position),
        "score": score, "abnormal": board is not answer.total and score is not None
        and score > answer.score_display_limit,
        "hour": hour, "day": day, "gap": None if answer.trend else answer.gap(board, position),
        "profileId": board.player_id(position), "playerLevel": level,
        "totalPower": power if type(power) is int and power > 0 else None,
        "favorite": _card(detail, "favoriteMember", member, art), "cards": cards,
    }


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


def build_cutoff(answer, *, assets, load, display_time, server_label, timezone_label,
                 catalogs=({}, {}), song_bands=None) -> HtmlSheet:
    event = answer.event
    ranks = answer.ranks
    boards = ((answer.total,) if answer.total else ()) + answer.boards
    files = {}
    # Snapshot objects can represent different songs with matching ranks.
    # Never join by rank alone or fall through to the previous song's player.
    details = [[b.player_detail(p) or {} for p in ranks] for b in boards]
    art = resolve(files, _requests((d for group in details for d in group), catalogs), load)
    mode = {"near": "near", "range": "list", "trend": "overview", "discrete": "detail"}[answer.request.mode]
    notes = list(answer.ranking_notes)
    if event.stale:
        notes.append("活动资料为旧快照")
    model = {
        "event": {"id": event.event_id, "title": event.title, "start": event.start_ms,
                  "end": event.end_ms, "state": answer.event_status_label, "active": event.status == "nowOn",
                  "banner": attach(files, assets.get(event.banner)) if event.banner else None},
        "region": server_label, "timezone": REGIONS[event.server].zone_label, "zone": region_hours(REGIONS[event.server]),
        "positions": list(ranks), "selection": answer.request.target_rank, "mode": mode, "boards": [],
    }
    for board, group in zip(boards, details):
        total = board is answer.total
        changes, plots = answer.timeline(board) if answer.trend else ({}, ())
        song = None
        if not total:
            jacket = board.song.jacket
            song = {"id": board.song.music_id, "title": board.song.title or f"曲目 {board.song.music_id}",
                    "cover": attach(files, assets.get(jacket)) if jacket else None}
        model["boards"].append({
            "song": song, "status": _status(answer, board),
            "rows": [_row(answer, board, p, detail, changes, catalogs, art) for p, detail in zip(ranks, group)],
            "plots": _plots(answer, plots),
        })
        if answer.trend:
            history = answer.total_history if total else answer.history_for(board)
            if history.warning:
                notes.append(history.warning)
        if ((total and board.source == "haneoka" and any(board.score(p) == 0 for p in ranks))
                or (not total and "source_zero" in board.value_states)):
            notes.append("来源零值含义未确认")
    model["notes"] = list(dict.fromkeys(note for note in notes if note))
    dense = mode == "list" and len(ranks) >= 40
    return HtmlSheet("cutoff", model, files, 1200 if dense else 1280, 1)
