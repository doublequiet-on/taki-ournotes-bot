# L3: Regional, single-image activity guide, including verified scoreless previews.
import logging

from ..domain.activity_guide import MEMBER, SUPPORT, bonus_levels, formations, guide_tracks
from ..domain.activity_infographic import source_date, source_name
from ..domain.info_catalog import CHALLENGE_EVENT, TRIAL_EVENT
from ..domain.regions import REGIONS
from ..domain.trial_route import trial_steps
from .guide_canvas import InfographicCanvas, LEFT, MINT, PANEL, RIGHT, STRIPE, WIDTH
from .guide_rewards import rewards, shop, stickers
from .haneoka_theme import font, lines
from .image_output import encode_image, reclaim_after_render
from .song_art import LINE, NIGHT, SOFT, TEXT, attribute, band_mark, fit, mark, wash

logger = logging.getLogger(__name__)


def _track_rows(c, tracks):
    if not tracks:
        return
    c.section('试炼曲' if c.data.event['eventType'] == TRIAL_EVENT else '挑战曲')
    for track in tracks:
        song = c.data.master['songs'][str(track.id)]
        rows = lines(track.title, 367, 36)
        h = max(120, len(rows)*46+62)
        c.reserve(h)
        cy = c.y+h//2
        c.art(song.get('jacketUrl') or track.image, LEFT, cy-50, 100, 100)
        for n, row in enumerate(rows):
            c.text(163, cy-20+(n-(len(rows)-1)/2)*46, row, 36, TEXT)
        c.text(163, cy+29+(len(rows)-1)*23, f'#{track.id}', 28, SOFT)
        if song['musicType'] != track.attribute:
            attribute(c, song['musicType'], 533, cy, 46)
            c.text(604, cy, '→', 32, SOFT, False, 'center')
        attribute(c, track.attribute, 628, cy, 46)
        for index, value in enumerate(track.levels):
            c.level(695+index*89, cy, index, value)
        c.y += h
        c.rule()


def _route(c):
    if not c.data.master or c.data.event['eventType'] != TRIAL_EVENT:
        return
    try:
        steps = trial_steps(c.data.master, c.data.event)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        # New mission families cannot silently inherit the current chart rules.
        logger.warning('Unsupported trial objectives type=%s', type(exc).__name__)
        steps = ()
    totals = c.data.extras.mission_totals
    if not steps and not totals:
        return
    if steps:
        c.section('试炼推荐选曲')
    for i, step in enumerate(steps):
        rows = []
        for play in step.plays:
            song = c.data.master['songs'][str(play.song_id)]
            title = source_name(song['musicTitle'])
            title_width = 266 if play.trial else 326
            names = lines(title, title_width, 32) if font(32).getlength(title) > title_width+55 else (title,)
            height = max(109, len(names)*39+58, len(play.conditions)*34+36)
            rows.append((play, song, names, title_width, height))
        h = sum(row[-1] for row in rows)+12*(len(rows)-1)
        c.reserve(h)
        cy = c.y+h//2
        if i%2 == 0:
            c.box((LEFT, c.y, RIGHT, c.y+h-1), PANEL, 0)
        prefix, bg = ('EX ', '#352c53') if step.ex else ('Lv.', '#283656')
        label = prefix+str(step.first)+(f'–{step.last}' if step.last != step.first else '')
        c.box((LEFT, c.y, 179, c.y+h-1), bg, 0)
        fit(c, 110, cy, label, 129, 31, TEXT, True, 'center')
        for j, (play, song, names, title_width, height) in enumerate(rows):
            if j:
                c.text(239, c.y+6, '+', 46, MINT, True, 'center')
                c.line(290, c.y+6, RIGHT, LINE)
                c.y += 12
            cy = c.y+height//2
            c.art(song.get('jacketThumbUrl') or song.get('jacketUrl'), 198, cy-41, 82, 82)
            band = source_name(song.get('bandName')) or source_name(song.get('artistName'))
            band_mark(c, band, 291, cy, 131, 76, song.get('bandId'))
            for n, title in enumerate(names):
                fit(c, 437, cy-19+(n-(len(names)-1)/2)*39, title, title_width, 32)
            baseline = cy+23+(len(names)-1)*19
            c.text(437, baseline, f'#{play.song_id}', 28, SOFT)
            c.text(569, baseline, '试炼曲' if play.trial else '激奏模式', 28, MINT if play.trial else SOFT, True)
            c.level(452+title_width, cy, play.difficulty, play.level)
            if play.trial:
                for n, text in enumerate(play.conditions):
                    fit(c, 922, cy+(n-(len(play.conditions)-1)/2)*35, text, 225, 29, MINT, True, 'center')
            else:
                for n, goal in enumerate(song['gekisou']['missionTypes']):
                    name, tint = {1: ('combo', '#87416b'), 2: ('luck', '#815942'), 3: ('just', '#30647e')}[goal]
                    x = 874+55*n
                    c.box((x, cy-23, x+46, cy+23), tint, 6)
                    mark(c, f'song/assets/gekisou-{name}.png', x, cy, 46, 46, fallback=name[0].upper())
            c.y += height
        c.rule()
    if totals:
        c.reserve(115)
        c.y += 24
        wash(c, (LEFT, c.y, WIDTH, 88), (STRIPE, NIGHT))
        c.text(62, c.y+43, '任务奖励合计', 31, SOFT, True)
        c.text(844, c.y+43, f'{totals[0]/10000:g} 万 PT', 33, TEXT, True, 'right')
        c.text(1020, c.y+43, f'{totals[1]/10000:g} 万徽章', 33, TEXT, True, 'right')
        c.y += 88
        c.rule()


def _bonus_values(row):
    return (row.points if row.card_type == MEMBER else row.item, row.power)


def _bonus_rows(c):
    effects = c.data.event.get('effects') or ()
    if not effects:
        return
    grouped = {}
    cards_by_id = {(name, card['resourceId']): card for effect in effects for name, card in effect['targets'].items()
                   if name in ('memberCard', 'supportCard')}
    for first, last in bonus_levels(effects):
        target = ('cards', 0) if first.target in ('memberCard', 'supportCard') else (first.target, first.id)
        group = grouped.setdefault((target, _bonus_values(first), _bonus_values(last)), {MEMBER: [], SUPPORT: []})
        group[first.card_type].append(first)
    c.section('活动加成')
    c.reserve(106)
    wash(c, (LEFT, c.y, WIDTH, 106), ('#303858', '#423656', '#2a314e'))
    for x, title, note in ((190, '成员卡', 'PT 与综合力'), (530, '留影卡', '徽章与综合力')):
        c.text(x, c.y+34, title, 36, TEXT, True, 'center')
        c.text(x, c.y+76, note, 29, SOFT, align='center')
    c.text(781, c.y+54, '首档', 32, TEXT, True, 'center')
    c.text(879, c.y+54, '→', 35, SOFT, align='center')
    c.text(967, c.y+54, '满档', 32, MINT, True, 'center')
    c.y += 106
    for row_index, ((target, start, end), roles) in enumerate(grouped.items()):
        cards = target[0] == 'cards'
        h = 162*max((len(group)+1)//2 for group in roles.values()) if cards else 96
        c.reserve(h)
        cy = c.y+h//2
        if row_index%2 == 0:
            c.box((LEFT, c.y, RIGHT, c.y+h-1), PANEL, 0)
        if cards:
            for role, center, width, height in ((MEMBER, 190, 92, 124), (SUPPORT, 530, 154, 86)):
                c.box((LEFT if role == MEMBER else 340, c.y, 339 if role == MEMBER else 720, c.y+h-1),
                      '#25314f' if role == MEMBER else '#2b2543', 0)
                for j, entry in enumerate(roles[role]):
                    row_size = min(2, len(roles[role])-j//2*2)
                    x = center-width//2+round((j%2-(row_size-1)/2)*(width+20))
                    y = cy-height//2+round((j//2-(len(roles[role])-1)//2/2)*162)
                    details = cards_by_id[entry.target, entry.id]
                    c.draw_card(details, x, y, width, height, f'#{entry.id}')
        else:
            center = 380 if all(roles.values()) else 190 if roles[MEMBER] else 530
            if target[0] == 'band':
                entry = (roles[MEMBER] or roles[SUPPORT])[0]
                band_mark(c, entry.name, center-92, cy, 184, 76, entry.id)
            else:
                attribute(c, target[1], center-34, cy, 68)
        for x, values, color in ((781, start, TEXT), (967, end, MINT)):
            if values[0] == values[1] and values[0] is not None:
                fit(c, x, cy, f'{values[0]:g}%', 134, 43, color, True, 'center')
            else:
                for n, value in enumerate(values):
                    fit(c, x, cy-20+40*n, '—' if value is None else f'{value:g}%', 130, 34, color, True, 'center')
        c.text(879, cy, '→', 38, SOFT, align='center')
        c.y += h
        c.rule()


def _teams(c, tracks):
    data = c.data
    if not data.scores:
        if (data.event.get('eventType') == TRIAL_EVENT or
                (data.event.get('eventType') == CHALLENGE_EVENT and data.event.get('musicRankingDisabled') is False)):
            c.reserve(81)
            c.text(LEFT, c.y+47, '模拟配队暂未完成' if tracks else '活动曲与模拟配队暂未完成', 31, SOFT)
            c.y += 81
        return
    c.section('模拟配队')
    master = data.master
    songs = {track.id: track for track in tracks}
    for n, team in enumerate(formations(data.scores, tracks)):
        c.reserve(350)
        if n:
            c.y += 18
        c.box((LEFT, c.y, RIGHT, c.y+333), PANEL, 0)
        for col, slot in enumerate((1, 2, 0, 3, 4)):
            center = LEFT+106+197*col
            member, support = team.members[slot], team.supports[slot]
            c.draw_card(master['members'][str(member)], center-65, c.y+25, 130, 174, f'#{member}', leader=slot == 0)
            c.draw_card(master['snapshots'][str(support)], center-85, c.y+219, 170, 96, f'#{support}')
        c.y += 333
        for score in team.songs:
            song = songs[score.song_id]
            titles = lines(song.title, 454, 34)
            h = 152+44*(len(titles)-1)
            c.reserve(h)
            c.box((LEFT, c.y, RIGHT, c.y+h-1), PANEL, 0)
            c.line(57, c.y, 1023, LINE)
            c.art(song.image, 61, c.y+h//2-57, 114, 114, fallback=f'#{song.id}')
            for k, title in enumerate(titles):
                c.text(195, c.y+44+k*44, title, 34, TEXT)
            width = font(34, False, titles[-1].isascii()).getlength(titles[-1])
            c.level(210+round(width), c.y+h-108, 3, score.expert, size=58)
            cy = c.y+h-45
            c.text(195, cy, '技能顺序', 29, SOFT)
            for k, pos in enumerate(score.skill_positions):
                member_id = team.members[pos-1]
                character = master['members'][str(member_id)]['characterId']
                face = master['characters'][str(character)].get('faceImage')
                cx = 359+89*k
                if k:
                    c.text(cx-44, cy, '›', 33, SOFT, align='center')
                c.draw.ellipse((cx-31, cy-31, cx+31, cy+31), fill='#787590')
                c.art(face, cx-30, cy-30, 60, 60, radius=30, fallback=f'#{member_id}')
            fit(c, 1020, c.y+h//2, f'{score.simulated_score:,}', 266, 47, TEXT, True, 'right')
            c.y += h
        c.rule()
    c.y += 18


def _pickups(c, pool, x, y, width):
    cards = sorted((r for r in pool.get('featured', ()) if r.get('pickup') is True
                    and r['resourceType'] in (MEMBER, SUPPORT)), key=lambda r: (r['resourceType'], r['resourceId']))
    if not cards:
        return y
    c.text(x, y+43, 'UP', 30, '#a4e1ff', True)
    left = x+58
    for card in cards:
        w, h = (61, 82) if card['resourceType'] == MEMBER else (104, 59)
        if left+w > x+width:
            y += 99
            left = x+58
        c.reserve(y-c.y+97)
        c.draw_card(card, left, y+(86-h)//2, w, h, f"#{card['resourceId']}")
        left += w+16
    return y+94


def _pools(c):
    pools = c.data.event.get('recruitments') or []
    if not pools:
        return
    if len(pools) > 12:
        raise ValueError('activity recruitment count limit')
    c.section('关联卡池')
    single = len(pools) == 1
    for start in range(0, len(pools), 2):
        c.reserve(362)
        bottom = c.y
        for i, pool in enumerate(pools[start:start+2]):
            x = LEFT+516*i
            key = str(pool['id'])
            path = c.data.extras.banners.get((key, c.region.code), pool.get('image'))
            w, h = (420, 180) if single else (484, 207)
            c.art(path, x, c.y if single else c.y+56, w, h, fallback=source_name(pool.get('title')))
            if single:
                x += w+32
            cy = c.y+(35 if single else 24)
            fit(c, x, cy, '#'+key, 140, 38, MINT, True)
            if until := source_date(pool.get('endAt')):
                fit(c, RIGHT if single else x+w, cy, c.stamp(until)+' 截止', 354, 30, TEXT, align='right')
            end = _pickups(c, pool, x, c.y+(74 if single else 278), RIGHT-x if single else w)
            bottom = max(bottom, end, c.y+h)
        c.y = bottom
        if start+2 < len(pools):
            c.y += 24


@reclaim_after_render
def render_infographic(period, data, *, load):
    canvas = InfographicCanvas(data, load, REGIONS[period.server])
    try:
        canvas.overview(period)
        awards, loops = rewards(canvas)
        tracks = guide_tracks(data.master, data.event) if data.master else ()
        stickers(canvas, tracks)
        _track_rows(canvas, tracks)
        _route(canvas)
        _bonus_rows(canvas)
        _teams(canvas, tracks)
        shop(canvas, awards, loops)
        _pools(canvas)
        canvas.reserve(38)
        canvas.paint_artwork()
        return encode_image(canvas.image.crop((0, 0, 1080, canvas.y+38)), close_input=True, strategy='sheet-private')
    finally:
        canvas.image.close()
