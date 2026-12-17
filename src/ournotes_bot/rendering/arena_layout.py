# L3
# Input: One immutable Arena view and injected artwork readers.
# Output: Complete stage, leaderboard, cross-season or race sheet.
# Pos: Rendering / Arena command family.
# Effects: Reads approved artwork only. No standings, player-profile or history queries.
from .arena_stage import stage
from .arena_panels import arena_panel
from .arena_panels_pillow import render_panel
from .haneoka_theme import frame


def _portrait(c, profile, art, x, cy, side):
    image = art.get((profile.avatar, (260,260))) if profile else None
    if image is None:
        return
    y = cy - side / 2
    border = frame(*c.xy(side, side), profile.rarity)
    c.image.paste(border, (c.px(x)-4, c.px(y)-4), border)
    c.paste(image, x, y, side, side, radius=3, contain=False)
    size = side * .27
    c.paste(art.get((profile.attribute, (68,68))), x+1, y+1, size, size)


def render_captured_panel(arena, sheet):
    """Keep the original AP observations and the portraits that already resolved."""
    from io import BytesIO
    from PIL import Image

    media = {}
    if sheet.model["panel"] == "race":
        players = dict(arena.players)
        for row in sheet.model["rows"]:
            player = players.get(row["position"])
            if player:
                for url, key in ((player.avatar, "avatar"), (player.attribute, "attr")):
                    if url and row.get(key) in sheet.assets:
                        media[url] = sheet.assets[row[key]]

    def load(url, size):
        if url in media:
            with Image.open(BytesIO(media[url])) as image:
                return image.convert("RGBA")
        return None

    return render_panel(arena, sheet.model, load, _portrait)


def render_arena(view, load, load_profile):
    sheet = view.arena
    r = sheet.standings
    if r is None:
        return stage(sheet)
    panel = arena_panel(sheet)
    if panel is not None:
        return render_panel(sheet, panel, load, _portrait)
    from .arena_rank_html import build_arena_rank
    from .ranking_layout import render_sheet
    return render_sheet(build_arena_rank(view, load, load_profile))
