# L3: One static Taki activity image from regional event facts and challenge results.
from collections import defaultdict
from datetime import datetime

from ..domain.activity_guide import guide_tracks, max_bonuses
from ..domain.info_catalog import ACTIVITY_ATTRIBUTES, CHALLENGE_EVENT, TRIAL_EVENT
from ..domain.regions import REGIONS

from ..domain.activity_infographic import (
    ITEM_LABELS, exchange_summary, reward_summary, source_date, source_name,
)
from .haneoka_theme import (
    ACCENT, DIFFICULTIES, INK, LINE, MUTED, Canvas, frame, lines, prepared_render_assets, rarity_icon,
)
from .image_output import encode_image, reclaim_after_render

LEFT, RIGHT = 54, 1026
WIDTH = RIGHT - LEFT


class InfographicCanvas(Canvas):
    def __init__(self, data, load, region):
        super().__init__(1080, 8192)
        self.data, self.load = data, load
        self.artwork, self.badges = [], []
        self.y = 0
        self.region = region

    def date(self, stamp):
        return datetime.fromtimestamp(stamp / 1000, self.region.tz).strftime('%Y-%m-%d %H:%M:%S')

    def name(self, values):
        if isinstance(values, list) and len(values) > 3 and source_name(values[3]):
            return source_name(values[3])
        return source_name(values)

    def section(self, title, note=''):
        self.line(LEFT, self.y, RIGHT, '#d9d4df')
        self.text(LEFT, self.y + 36, title, 38, INK, True)
        if note:
            self.text(RIGHT, self.y + 36, note, 32, MUTED, align='right')
        self.y += 70

    def art(self, path, x, y, w, h):
        if path:
            self.artwork.append((self.data.image(path), (w, h), x, y, 8))

    def paint_artwork(self):
        # Load unique requests in the existing bounded pool, then layer each
        # card, attribute and rarity in order on the drawing thread.
        requests = [(url, size) for url, size, *_ in self.artwork]
        with prepared_render_assets(requests, self.load) as assets:
            for url, size, x, y, radius in self.artwork:
                image = assets[url, size]
                if image is not None:
                    self.paste(image, x, y, *size, contain=True, radius=radius)
        for badge, right, bottom in self.badges:
            self.image.paste(badge, (right-badge.width, bottom-badge.height), badge)

    def paragraph_row(self, title, value):
        self.text(LEFT, self.y + 22, title, 32, INK, True)
        self.y = self.paragraph(LEFT + 176, self.y, value, WIDTH - 176, 32, 44, MUTED) + 12

    def overview(self, period):
        event = self.data.event
        self.text(LEFT, 52, f'{self.region.label} · 活动一图流', 38, ACCENT, True)
        self.text(RIGHT, 52, self.region.zone_label, 34, ACCENT, True, 'right')
        self.y = self.paragraph(LEFT, 94, self.name(event.get('title')) or period.title, WIDTH, 44, 58, INK, True)
        self.art(event['image'], LEFT + 26, self.y + 36, 420, 180)
        x = LEFT + 498
        self.text(x, self.y + 27, f'活动 ID {period.event_id}', 32, MUTED)
        for offset, label, stamp in ((73, '开始', period.start), (147, '结束', period.end)):
            self.text(x, self.y + offset, label, 30, MUTED)
            self.text(x, self.y + offset + 36, self.date(stamp), 36, INK, True)
        if self.data.exchange and (deadline := source_date(self.data.exchange.get('endAt'))):
            self.text(LEFT + 26, self.y + 241, '徽章兑换截止 ' +
                      self.date(deadline), 32, ACCENT, True)
        self.y += 270

    def bonuses(self):
        effects = self.data.event.get('effects')
        if not effects:
            return
        self.section('满档加成')
        columns = ((570, '活动 PT'), (770, '活动道具'), (970, '综合力'))
        self.text(LEFT, self.y+24, '加成对象', 32, MUTED)
        for x, label in columns:
            self.text(x, self.y+24, label, 32, MUTED, True, 'center')
        self.y += 52
        for bonus in max_bonuses(effects):
            kind = '成员卡' if bonus.card_type == 2 else '留影卡'
            target = {'attribute': ACTIVITY_ATTRIBUTES.get(bonus.id), 'band': bonus.name}.get(bonus.target)
            label = f'{kind} · {target}' if target else f'{kind} ID {bonus.id}'
            end = self.paragraph(LEFT, self.y+9, label, 446, 32, 44, INK, True)
            for (x, _), value in zip(columns, (bonus.points, bonus.item, bonus.power)):
                self.text(x, self.y+31, '—' if value is None else f'+{value:g}%', 34,
                          MUTED if value is None else ACCENT, True, 'center')
            self.y = end + 9
            self.line(LEFT, self.y, RIGHT, '#e1dce7')
        self.y += 20

    def tracks(self):
        if not self.data.master:
            event = self.data.event
            if event['eventType'] == TRIAL_EVENT or (event['eventType'] == CHALLENGE_EVENT
                                                     and event.get('musicRankingDisabled') is False):
                self.y = self.paragraph(LEFT, self.y, '活动曲与模拟配队暂未完成', WIDTH, 32, 46, MUTED) + 12
            return
        tracks = guide_tracks(self.data.master, self.data.event)
        self.section('试炼曲' if self.data.event['eventType'] == TRIAL_EVENT else '挑战曲')
        for track in tracks:
            song = self.data.master['songs'][str(track.id)]
            self.art(song.get('jacketUrl') or track.image, LEFT, self.y+6, 106, 106)
            x = LEFT + 128
            end = self.paragraph(x, self.y+4, self.name(song['musicTitle']), 594, 35, 46, INK, True)
            self.text(RIGHT, self.y+25, f'{ACTIVITY_ATTRIBUTES[track.attribute]} · {track.id}', 31, MUTED, align='right')
            for index, ((name, (bg, fg)), level) in enumerate(zip(DIFFICULTIES.items(), track.levels)):
                left = x + index*214
                self.box((left, end+10, left+200, end+58), bg, 14)
                self.text(left+100, end+34, f'{name} {level}', 32, fg, True, 'center')
            self.y = end + 82
        if not self.data.scores:
            self.y = self.paragraph(LEFT, self.y, '模拟配队暂未完成', WIDTH, 32, 46, MUTED) + 12

    def item_grid(self, rows):
        columns = 2 if any(row[3] is not None for row in rows) else 3
        width = WIDTH // columns
        for start in range(0, len(rows), columns):
            chunk = rows[start:start+columns]
            headings = [lines(row[0], width-76, 32, True) for row in chunk]
            h = max(map(len, headings)) * 42
            for index, ((_, path, amount, price), heading) in enumerate(zip(chunk, headings)):
                x = LEFT + index*width
                self.art(path, x, self.y + 11, 44, 44)
                cy = self.y + 21
                for label in heading:
                    self.text(x+53, cy, label, 32, INK, True)
                    cy += 42
                self.text(x+53, self.y+h+21, f'×{amount:,}', 31, MUTED)
                if price is not None:
                    self.text(x+width-22, self.y+h+21, f'{price:,} 徽章', 31, ACCENT, align='right')
            self.y += h + 52
            self.line(LEFT, self.y, RIGHT, '#e1dce7')

    def rewards(self):
        fixed, thresholds, specials = reward_summary(self.data.event)
        self.section('本期奖励汇总')
        if fixed:
            self.text(LEFT, self.y + 20, '累计 PT 固定奖励', 31, ACCENT, True)
            self.text(RIGHT, self.y + 20, f'{max(thresholds.values()):,} PT 领齐所列道具', 31, MUTED, align='right')
            self.y += 52
            images = {row['reward'].get('resourceId'): row['reward'].get('image') for row in self.data.event['rewards']
                      if row.get('sourceTable') == 'MasterEventAchievementReward'
                      and isinstance(row.get('reward'), dict) and row['reward'].get('kind') == 'Item'}
            self.item_grid([(name, images.get(item), amount, None) for name, amount, item in fixed])
        if specials:
            self.text(LEFT, self.y + 28, '限定奖励与门槛', 31, ACCENT, True)
            self.y += 52
        for reward, tiers in specials:
            self.art(reward.get('image'), LEFT, self.y + 5, 94, 68)
            title = self.name(reward.get('name')) or f"奖励 ID {reward['resourceId']}"
            end = self.paragraph(LEFT + 112, self.y + 3, title, 555, 32, 44, INK, True)
            first = min(threshold for threshold, _ in tiers)
            self.text(RIGHT, self.y + 25, f'{first:,} PT' + (' 首份' if len(tiers) > 1 else ''), 32, ACCENT, True, 'right')
            if len(tiers) > 1:
                end = self.paragraph(LEFT + 112, end + 4, f'{max(t for t,_ in tiers):,} PT 领齐 {sum(n for _,n in tiers):,} 份',
                                     555, 31, 43, MUTED)
            self.y = max(end + 14, self.y + 88)
            self.line(LEFT, self.y, RIGHT, '#e1dce7')
        for row in self.data.event['rewards']:
            if row.get('sourceTable') != 'MasterEventAchievementLoopReward':
                continue
            raw, reward = row['raw'], row['reward']
            name = ITEM_LABELS.get(reward['resourceId']) or self.name(reward.get('name'))
            self.paragraph_row('循环奖励', f"{raw['_loopStartEventPoint']:,} PT 后，每 {raw['_loopEventPoint']:,} PT 领取\n"
                               f"{name} ×{reward['count']:,}")
        self.y += 22

    def shop(self):
        trades = exchange_summary(self.data.exchange)
        if not trades:
            return
        self.section('徽章商店可换道具', '限购总量 · 换完所需徽章')
        rows = []
        for reward, quantity, cost in trades:
            name = (ITEM_LABELS.get(reward['resourceId']) if reward.get('kind') == 'Item' else None)
            rows.append((name or self.name(reward.get('name')) or f"道具 ID {reward['resourceId']}",
                         reward.get('image'), quantity, cost))
        self.item_grid(rows)
        self.y += 20

    def draw_card(self, card, x, y, width, height, label):
        border = frame(width, height, card['rarity'])
        self.image.paste(border, (x-4, y-4), border)
        self.art(card.get('image'), x, y, width, height)
        url = self.data.attribute(card.get('attribute'))
        if url:
            self.artwork.append((url, (28, 28), x+2, y+2, 0))
        rarity, badge = rarity_icon(card['rarity'], 40, 30)
        if badge is not None:
            self.badges.append((badge, x+width-5, y+height-5))
        elif rarity:
            label += ' ' + rarity
        return label

    def challenge(self):
        data = self.data
        if not data.scores:
            return
        self.section('模拟配队', 'EXPERT · AP · 开场卡库满培养')
        members, snaps = data.inventory
        self.y = self.paragraph(LEFT, self.y, f'成员卡 {members} 张 · 留影卡 {snaps} 张 · 角色与乐曲记忆加成按 0',
                                WIDTH, 32, 46, MUTED)
        self.y = self.paragraph(LEFT, self.y, '25 位角色 Rank 30 · 乐器 Lv.15 · TGW CARD Lv.16',
                                WIDTH, 32, 46, MUTED) + 8
        groups = {}
        for score in data.scores:
            key = (tuple(score['members']), tuple(score['snaps']))
            groups.setdefault(key, len(groups) + 1)
        for score in data.scores:
            song = data.master['songs'][str(score['songId'])]
            self.art(song.get('jacketUrl') or song.get('jacketThumbUrl'), LEFT, self.y+5, 66, 66)
            end = self.paragraph(LEFT+87, self.y+2, self.name(song['musicTitle']), 560, 33, 44, INK, True)
            order = ' → '.join(key[1:] for key in score['order'])
            group = groups[(tuple(score['members']), tuple(score['snaps']))]
            note = ('阵容 ' + str(group) + ' · ' if len(groups) > 1 else '')
            note += '技能顺序 ' + order
            end = self.paragraph(LEFT+87, end+3, note, 660, 31, 43, MUTED)
            self.text(RIGHT, self.y+24, f"{score['score']:,}", 35, ACCENT, True, 'right')
            self.text(RIGHT, self.y+69, '模拟最高分' if score['proven'] else '限时搜索结果', 31, MUTED, align='right')
            self.y = max(self.y+96, end+12)
            self.line(LEFT,self.y,RIGHT,'#e1dce7')
        for (members, snaps), group in groups.items():
            names = []
            for member in members:
                card = data.master['members'][member[1:]]
                character = data.master['characters'][str(card['characterId'])]
                names.append(self.name(character.get('name') or character.get('characterName')).split(' / ')[-1])
            heading = '共用阵容' if len(groups) == 1 else f'阵容 {group}'
            self.y = self.paragraph(LEFT, self.y+8, f'{heading} · 队长 {names[0]}', WIDTH, 33, 46, INK, True) + 12
            name_y = self.y + 154
            caption_y = name_y + max(len(lines(name, 188, 31, True)) for name in names) * 42 + 3
            snapshot_y = caption_y
            for index, (member, name) in enumerate(zip(members, names)):
                x = LEFT+index*196
                card = data.master['members'][member[1:]]
                label = self.draw_card(card, x, self.y, 108, 144, f'成员 {member[1:]}')
                self.paragraph(x, name_y, name, 188, 31, 42, INK, True)
                end = self.paragraph(x, caption_y, label, 188, 31, 42, MUTED)
                snapshot_y = max(snapshot_y, end + 13)
            for index, snap in enumerate(snaps):
                x = LEFT+index*196
                card = data.master['snapshots'][snap[1:]]
                label = self.draw_card(card, x, snapshot_y, 144, 81, f'留影 {snap[1:]}')
                end = self.paragraph(x, snapshot_y+87, label, 188, 31, 42, MUTED)
                self.y = max(self.y, end + 15)

    def recruitment(self):
        pools = self.data.event.get('recruitments') or []
        if not pools:
            return
        self.section('关联卡池')
        for row in pools:
            self.art(row.get('image'), LEFT, self.y, 300, 129)
            x = LEFT + 324
            end = self.paragraph(x, self.y+6, self.name(row.get('title')), RIGHT-x, 33, 46, INK, True)
            until = source_date(row.get('endAt'))
            detail = f"卡池 ID {row['id']}" + (f' · {self.date(until)} 截止' if until else '')
            end = self.paragraph(x, end+6, detail, RIGHT-x, 31, 44, MUTED)
            featured = defaultdict(list)
            for card in row.get('featured', ()):
                if card.get('pickup') is True:
                    featured[card.get('resourceType')].append(str(card.get('resourceId')))
            notes = [label+' '+ '、'.join(featured[key]) for key,label in ((2,'UP 成员'),(3,'UP 留影')) if featured[key]]
            if notes:
                end = self.paragraph(x, end+4, ' · '.join(notes), RIGHT-x, 31, 44, MUTED)
            self.y = max(self.y+150, end+16)


@reclaim_after_render
def render_infographic(period, data, *, load):
    canvas = InfographicCanvas(data, load, REGIONS[period.server])
    try:
        canvas.overview(period)
        canvas.tracks()
        canvas.bonuses()
        canvas.rewards()
        canvas.shop()
        canvas.challenge()
        canvas.recruitment()
        canvas.line(LEFT, canvas.y, RIGHT, LINE)
        y = canvas.y+20
        canvas.text(LEFT, y+20, f'Taki · 资料来源 Haneoka {canvas.region.label}', 31, MUTED)
        if y + 46 > canvas.height:
            raise ValueError('activity infographic too tall')
        canvas.paint_artwork()
        return encode_image(canvas.image.crop((0, 0, 1080, y+46)), close_input=True, preserve_size=True)
    finally:
        canvas.image.close()
