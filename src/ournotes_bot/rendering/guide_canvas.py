"""The artwork queue and shared geometry for one regional activity guide."""
from datetime import datetime

from PIL import Image, ImageDraw, ImageOps

from ..domain.activity_infographic import source_date, source_name
from ..domain.info_catalog import CHALLENGE_EVENT, TRIAL_EVENT
from .haneoka_theme import Canvas, font, frame, lines, prepared_render_assets, rarity_icon
from .night_assets import icon
from .song_art import LINE, NIGHT, SOFT, TEXT, attribute, fit, wash

LEFT, RIGHT = 40, 1040
WIDTH = RIGHT - LEFT
MINT = '#97ebda'
PANEL = '#22223c'
STRIPE = '#282742'
GOLD = '#f4d594'
_LEVELS = (('#70d9f3', '#4678ae'), ('#71daa5', '#4090a9'),
           ('#e6c76d', '#b57e54'), ('#e9807f', '#ad3c46'))
_TITLES = {'聖なる灯の下、迷い子たちは': '圣夜华灯下，迷途的孩子们', '光、ゆびのすきまから。': '光，自指缝间洒落。'}


def _shade(image, box, opacity, *, vertical=False, color=NIGHT):
    ramp = Image.new('L', (len(opacity), 1))
    ramp.putdata(opacity)
    if vertical:
        ramp = ramp.transpose(Image.Transpose.ROTATE_270)
    image.paste(color, box, ramp.resize((box[2] - box[0], box[3] - box[1]), Image.Resampling.BILINEAR))


class InfographicCanvas(Canvas):
    def __init__(self, data, load, region):
        super().__init__(1080, 8192)
        self.draw.rectangle((0, 0, self.width, self.height), fill=NIGHT)
        self.data, self.load = data, load
        self.artwork, self.badges, self.cards = [], [], []
        self.y = 0
        self.region = region

    def reserve(self, height):
        if self.y + height <= self.height:
            return
        self.height = max(self.y + height, self.height + 4096)
        if self.height > 20_480:
            raise ValueError('activity infographic exceeds background render budget')
        sheet = Image.new('RGB', (self.width, self.height), NIGHT)
        sheet.paste(self.image)
        self.image.close()
        self.image, self.draw = sheet, ImageDraw.Draw(sheet)

    def date(self, stamp):
        return datetime.fromtimestamp(stamp / 1000, self.region.tz).strftime('%Y-%m-%d %H:%M:%S')

    def stamp(self, ms, *, full=False):
        value = self.date(ms)[:16]
        if not full and value[:4] == self.year:
            value = value[5:]
        return value.replace('-', '/')

    def section(self, title, *, until=RIGHT):
        self.reserve(110)
        cy = self.y + 68
        self.text(LEFT, cy, title, 47, TEXT, True)
        x = LEFT + int(font(47, True).getlength(title)) + 26
        wash(self, (x, cy, until - x, 3), ('#818dae', NIGHT))
        self.y += 110

    def rule(self):
        self.line(LEFT, self.y, RIGHT, LINE)

    def art(self, path, x, y, w, h, *, radius=0, fallback=''):
        if path:
            self.artwork.append((self.data.image(path), (w, h), x, y, radius, fallback))
        elif fallback:
            self._fallback(x, y, w, h, fallback)

    def _fallback(self, x, y, w, h, label):
        size = min(h, 30)
        rows = lines(label, w, size)
        if len(rows)*(size+6) > h:
            rows = (label,)
        for i, row in enumerate(rows):
            cy = y+h/2+(i-(len(rows)-1)/2)*(size+6)
            fit(self, x+w/2, cy, row, w, size, SOFT, align='center')

    def paint_artwork(self):
        requests = [(url, size) for url, size, *_ in self.artwork]
        with prepared_render_assets(requests, self.load) as assets:
            for url, size, x, y, radius, fallback in self.artwork:
                image = assets[url, size]
                if image is not None:
                    self.paste(image, x, y, *size, contain=True, radius=radius)
                elif fallback:
                    self._fallback(x, y, *size, fallback)
        for badge, right, bottom in self.badges:
            self.image.paste(badge, (right-badge.width, bottom-badge.height), badge)
        for card in self.cards:
            self._card_labels(*card)

    def draw_card(self, card, x, y, width, height, label, *, leader=False):
        support = width > height
        symbol = min(30, round(min(width, height)*.29))
        rarity, badge = rarity_icon(card['rarity'], round(symbol*1.35), symbol)
        family = 'support' if support else 'member'
        rim = icon(f'{family}-list/media/frame-{rarity}.png', (width+8, height+8), stretch=True)
        border = rim or frame(width, height, card['rarity'])
        self.image.paste(border, (x-4, y-4), border)
        self.art(card.get('image'), x, y, width, height)
        color = card.get('attribute', card.get('cardType'))
        url = self.data.attribute(color)
        if url:
            self.artwork.append((url, (symbol, symbol), x+2, y+2, 0, ''))
        if badge is not None:
            self.badges.append((badge, x+width-5, y+height-5))
        if label.startswith('#'):
            self.cards.append((x, y, width, height, label, leader, color if not url else None, symbol))
        return label + (' ' + rarity if rarity and badge is None else '')

    def _card_labels(self, x, y, w, h, label, leader, color, symbol):
        if color:
            attribute(self, color, x+1, y+symbol/2+1, symbol)
        size = min(24, max(16, round(min(w, h)*.26)))
        width = min(w-3, round(font(size, True, True).getlength(label))+10)
        self.draw.rectangle((x, y+h-size-5, x+width, y+h-1), fill='#15142c')
        fit(self, x+4, y+h-size/2-2, label, width-6, size, bold=True)
        if leader:
            self.draw.rectangle((x+w-56, y-2, x+w+2, y+31), fill=GOLD)
            self.text(x+w-27, y+14, '队长', 22, '#302138', True, 'center')

    def level(self, x, cy, index, level, *, size=78):
        w, h = size, round(size*.91)
        top = round(cy-h/2)
        light, dark = _LEVELS[index]
        tile = Image.new('RGB', (w, h), light)
        _shade(tile, (0, 0, w, h), (25, 150, 235), color=dark)
        mask = Image.new('L', tile.size)
        bounds = (0, 0, w-1, h-1)
        corners = (True, False, True, False)
        ImageDraw.Draw(mask).rounded_rectangle(bounds, radius=h*.28, fill=255, corners=corners)
        ImageDraw.Draw(tile).rounded_rectangle(bounds, radius=h*.28, outline=light, corners=corners)
        self.image.paste(tile, (x, top), mask)
        self.text(x+w/2, cy, str(level), round(size*.54), TEXT, True, 'center')

    def _portrait(self, event, height):
        self.draw.rectangle((0, 0, self.width, height), fill='#20294b')
        image = None
        path = event.get('backgroundImage')
        if path:
            image = self.load(self.data.image(path), (1440, 1080))
        if image is None:
            if event.get('image'):
                self.art(event['image'], 636, (height-174)//2, 412, 174)
            return
        with image:
            left, top = (391, -122) if event['eventType'] == CHALLENGE_EVENT else (282, -191)
            with ImageOps.contain(image, (1440, 1080), Image.Resampling.LANCZOS) as hero:
                self.image.paste(hero, (left, top), hero if hero.mode == 'RGBA' else None)
        self.draw.rectangle((0, height, self.width, height+1080), fill=NIGHT)
        _shade(self.image, (left, 0, self.width, height), (255, 243, 153, 48, 8, 0, 0), color='#20294b')
        _shade(self.image, (0, height//2, self.width, height), (0, 25, 85, 153, 255), vertical=True)

    def overview(self, period):
        event = self.data.event
        self.year = self.date(period.start)[:4]
        titles = event.get('title') or []
        localized = source_name(titles[3]) if isinstance(titles, list) and len(titles) > 3 else ''
        name = localized or _TITLES.get(source_name(titles)) or period.title or source_name(titles)
        size = 73 if len(name) > 9 else 62
        while len(lines(name, 562, size, True)) > 2 and size > 40:
            size -= 3
        rows = lines(name, 562, size, True)
        if len(rows) == 2:
            # Keep a clause together if both lines still fit the dark side of the portrait.
            cuts = [j for j, char in enumerate(name, 1) if char in '，、。：！？ ' and j < len(name)
                    and max(font(size, True).getlength(part) for part in (name[:j], name[j:])) <= 562]
            if cuts:
                split = min(cuts, key=lambda j: abs(len(name)-2*j))
                rows = (name[:split].strip(), name[split:].strip())
        start = max(337, 121 + len(rows)*round(size*1.32))
        dates = [('活动开始', period.start), ('活动结束', period.end)]
        if self.data.exchange and (end := source_date(self.data.exchange.get('endAt'))):
            dates.append(('兑换截止', end))
        self.y = start + len(dates)*48 + 5
        self.reserve(1080)
        self._portrait(event, self.y)
        kind = {TRIAL_EVENT: '演出试炼', CHALLENGE_EVENT: '挑战演出'}.get(event.get('eventType'), '活动')
        title = f'{kind}  #{period.event_id}'
        fit(self, LEFT, 58, title, 300, 35, SOFT, True)
        server = f'{self.region.label}  {self.region.zone_label}'
        fit(self, LEFT+min(300, font(35, True).getlength(title))+34, 58, server, 296, 30, SOFT)
        for index, row in enumerate(rows):
            fit(self, LEFT, (start+64)/2 + (index-(len(rows)-1)/2)*round(size*1.32),
                row, 562, size, bold=True)
        for index, (label, ms) in enumerate(dates):
            y = start + index*48
            self.text(LEFT, y, label, 32, MINT if index == 2 else SOFT)
            self.text(194, y, self.stamp(ms, full=True), 34, MINT if index == 2 else TEXT, True)
        wash(self, (LEFT, self.y-2, WIDTH, 2), ('#667399', NIGHT))
