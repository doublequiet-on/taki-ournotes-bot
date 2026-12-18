"""Assemble the HTML arena board from the already captured public view."""
from .arena_panels import WIDTH, arena_panel
from .html_sheet import HtmlSheet
from .night_board import stamp
from .ranking_html_assets import RARITY, resolve


def _notices(view, result):
    notes = []
    for row in view.rows:
        if row.title in ("部分取数失败", "走势说明"):
            notes.extend(row.body)
        if row.title == "未取得可信的结束榜":
            notes.append(row.title)
        if row.title == "暂无可用观测":
            notes.append(row.title + "　" + "、".join(row.body))
    if view.arena.all_bands:
        return notes
    if result.view in ("overview", "lines", "near", "board"):
        groups = {}
        for row in result.rows:
            if row.observed_ms is not None:
                groups.setdefault(row.observed_ms, []).append(f"T{row.position}")
        if len(groups) > 1:
            for clock, ranks in groups.items():
                notes.append(" / ".join(ranks) + "　观测于 " + stamp(clock, result.region, "%m/%d %H:%M:%S"))
    states = {"source_zero": "来源零值，含义未确认", "stale": "旧快照", "unknown_time": "观测时间未知",
              "conflict": "来源冲突", "unknown_source": "来源未确认", "unknown_freshness": "新鲜度未知"}
    for state, message in states.items():
        affected = [f"T{r.position}" for r in result.rows if r.state == state]
        if affected:
            notes.append(message if len(affected) == len(result.rows) else message + "　" + " / ".join(affected))
    return notes


def build_arena_panel(view):
    panel = arena_panel(view.arena)
    if panel is not None:
        panel['notes'] = _notices(view, view.arena.standings)
    return panel


def build_arena_rank(view, load, load_profile) -> HtmlSheet:
    sheet = view.arena
    panel = build_arena_panel(view)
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
    from .cutoff_html import build_arena_roster
    return build_arena_roster(view, load, load_profile, _notices(view, sheet.standings))
