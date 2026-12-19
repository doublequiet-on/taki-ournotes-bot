"""Assemble the HTML arena board from the already captured public view."""
from .arena_panels import WIDTH, arena_panel
from .html_sheet import HtmlSheet
from .ranking_html_assets import RARITY, resolve


def build_arena_panel(view):
    panel = arena_panel(view.arena)
    if panel is not None:
        panel['notes'] = []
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
    return build_arena_roster(view, load, load_profile)
