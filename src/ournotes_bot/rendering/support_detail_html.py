"""Five support-card themes fed by one captured query and its translated text."""
from datetime import date, datetime
import re

from ..data import SupportCard
from ..domain.attributes import ATTRIBUTE_NAMES
from ..domain.regions import CURRENT_REGION
from ..domain.skill_facts import skill_ids
from .html_sheet import HtmlSheet

_RARITY = {2: 'R', 3: 'SR', 4: 'SSR', 10: 'EX'}
_CATEGORIES = {'permanent': '常驻', 'limited': '限定', 'event': '活动', 'gift': '赠送', 'pass': '通行证'}
_BANDS = {1: 'MyGO!!!!!', 2: 'Ave Mujica', 3: '梦限大MewType', 4: 'millsage', 5: '一家Dumb Rock!'}
_ATTR = {1: 'Red', 2: 'Blue', 3: 'Green', 4: 'Yellow', 5: 'Purple'}
# MasterParameter.type_link_base_bonus_rate, before MasterSupportCardRank increments.
_TYPE_LINK_BASE = 500
_LAUNCH = date(2026, 9, 24)
_NUMBER = re.compile(r'(\d+(?:\.\d+)?)(%|次|秒)?')


def _attribute(key):
    return dict(name=ATTRIBUTE_NAMES[key], image=f'attr-{_ATTR[key]}.png')


def _band_icon(key):
    return dict(name=_BANDS[key], image='band_Icon_mygo.png' if key == 1 else f'band-{key}-emblem.png')


def _tier_rows(text, band):
    """Only project comparable readings. A changed sentence needs the full level copy."""
    first = text[0]
    member = re.search(r'若为「(.+?)」成员', first)
    if member and member[1].replace(' ', '') != _BANDS.get(band, '').replace(' ', ''):
        return None
    timing = re.match(r'(JUST|COMBO)激奏开始后\d+秒内', first)
    if timing:
        kind = timing[1]
        window = re.compile(kind + r'激奏(?:开始后(\d+)秒内|期间)')
        matches = [window.match(line) for line in text]
        if not all(matches) or len({window.sub('', line, 1) for line in text}) != 1:
            return None
        values = [m[1] + '秒内' if m[1] else '全程' for m in matches]
        return [dict(label=kind + '激奏开始后', values=values)]
    if len({_NUMBER.sub(lambda m: '#' + (m[2] or ''), line) for line in text}) != 1:
        return None
    columns = zip(*(_NUMBER.findall(line) for line in text))
    rows = []
    for match, values in zip(_NUMBER.finditer(first), columns):
        if len(set(values)) == 1:
            continue
        before = first[:match.start()]
        conditional = member and match.start() > member.start()
        if before.endswith('最高'):
            label = member[1] + '成员上限' if conditional else ('通常上限' if first.count('最高') > 1 else '上限')
        elif before.endswith('有'):
            label = '发动概率'
        elif conditional:
            label = member[1] + '成员'
        elif before.endswith('最多') and '最多可触发' not in first:
            label = '最多'
        elif before.endswith('提升') and '最高' in first and '每获得' in first:
            label = '每次提升'
        elif member:
            label = '通常'
        elif before.endswith('LIFE回复'):
            label = 'LIFE回复'
        elif before.endswith('延长'):
            label = '延长'
        else:
            return None
        rows.append(dict(label=label, values=[n + unit for n, unit in values]))
    return rows


def _bonus_event(card, bands, record, banner):
    """Dedicated effects and same-rank generic effects must share both benefit curves."""
    colors, teams = set(), set()
    own, other = [], []
    for section in record.details:
        if section.name != '加成':
            continue
        for fact in section.facts:
            if fact.bonus_constraint != 3:
                continue
            if fact.reference and fact.reference != (3, card.id):
                continue
            if not fact.simple_target:
                return None
            values = dict(fact.bonus_tiers)
            benefit = values.get('徽章加成') or values.get('活动道具加成')
            if (not benefit or benefit != values.get('战力加成') or len(benefit) != 5
                    or any(n is None for n in benefit)):
                return None
            if fact.reference:
                own.append(benefit)
            elif fact.bonus_attribute in _ATTR:
                colors.add(fact.bonus_attribute)
                if fact.bonus_attribute == card.card_type:
                    other.append(benefit)
            elif fact.bonus_band_names:
                team = next((n for n in _BANDS if fact.image_url == _expected_image(
                    f"/assets/{card.catalog.get('server', 'jp')}/Assets/AddressableResources/Band/{n}/band_logo.png", record.release)), None)
                if not team:
                    return None
                teams.add(team)
                if team in bands:
                    other.append(benefit)
            else:
                return None
    if len(own) != 1:
        return None
    targets = []
    if colors:
        targets.append(dict(label='属性', icons=[_attribute(n) for n in sorted(colors)]))
    if teams:
        targets.append(dict(label='乐队', icons=[_band_icon(n) for n in sorted(teams)]))
    total = [sum(col) for col in zip(*(own + other))]
    bonuses = [[name, *(f'+{n:g}%' for n in nums)]
               for name, nums in (('合计', total), ('其中专属', own[0]))]
    return dict(id=record.id, name=record.title, scope='活动道具掉落、本卡活动综合力',
                banner=banner, targets=targets, bonuses=bonuses)


_LABELS = {
    '常驻': ('常設', 'Permanent'), '限定': ('限定', 'Limited'), '活动': ('イベント', 'Event'),
    '赠送': ('配布', 'Gift'), '通行证': ('パス', 'Pass'), '演出支援': ('ライブ', 'LIVE'),
    '激奏支援': ('ゲキソウ', 'RUSH'), '通常': ('通常', 'Base'), '上限': ('上限', 'Cap'),
    '通常上限': ('通常上限', 'Base cap'), '最多': ('最大', 'Max.'), '每次提升': ('1回ごと', 'Per hit'),
    '发动概率': ('発動確率', 'Chance'), '延长': ('延長', 'Duration'), 'LIFE回复': ('回復', 'LIFE'),
    'COMBO激奏开始后': ('COMBO開始後', 'COMBO window'), 'JUST激奏开始后': ('JUST開始後', 'JUST window'),
    '同属性联动': ('同タイプ連携', 'Type link'), '等级上限': ('レベル上限', 'Level cap'),
    '属性': ('タイプ', 'Type'), '乐队': ('バンド', 'Band'), '合计': ('合計', 'Total'),
    '其中专属': ('個別分', 'Card only'), '当期精选': ('ピックアップ', 'Featured'),
    '活动道具掉落、本卡活动综合力': ('イベントアイテム獲得量・このスナップの総合力', 'Event item drops and this Snap’s event power'),
}


def _translate(model, locale):
    idx = 0 if locale == 'ja' else 1

    def label(text):
        if text.endswith('成员上限'):
            return ('バンド上限', 'Band cap')[idx]
        if text.endswith('成员'):
            return ('対象バンド', 'Band bonus')[idx]
        return _LABELS[text][idx]

    model['category'] = label(model['category'])
    for row in model['growth']:
        row[0] = label(row[0])
    for skill in model['skills']:
        skill['role'] = label(skill['role'])
        for row in skill['rows']:
            row['label'] = label(row['label'])
            for src, jp, en in (('秒内', '秒間', 's'), ('秒', '秒', 's'), ('全程', '常時', 'Full'), ('次', '回', '×')):
                row['values'] = [v.replace(src, jp if idx == 0 else en) for v in row['values']]
    for event in model['events']:
        event['scope'] = label(event['scope'])
        for target in event['targets']:
            target['label'] = label(target['label'])
        for row in event['bonuses']:
            row[0] = label(row[0])
    for pool in model['gachas']:
        pool['role'] = label(pool['role'])


def _expected_image(path, release):
    """Compare fixed catalog image identities without fetching or constructing a request."""
    if not re.fullmatch(r"r-[a-f0-9]{20}", release):
        return None
    return f"https://haneoka.org{path}?release={release}"


def build_support_detail(card, art, locale='zh', *, activities=()):
    """Use only the selected card and campaign records from the same captured catalog."""
    if not isinstance(card, SupportCard) or locale not in ('zh', 'ja', 'en'):
        return None
    meta = card.catalog
    if (meta.get('source') != 'haneoka' or not meta.get('detail_loaded')
            or not meta.get('character_links_complete') or meta.get('detail_stale')
            or meta.get('acquisition') not in _CATEGORIES or card.card_type not in _ATTR
            or card.rarity not in _RARITY or not card.start_at or not card.title):
        return None
    people = meta.get('people', [])
    bands = list(dict.fromkeys(p['band'] for p in people))
    members = [p['name'].get(locale) or p['name'].get('ja') for p in people]
    if (not people or not all(members) or [p['id'] for p in people] != meta.get('character_ids')
            or bands != meta.get('band_ids') or any(b not in _BANDS for b in bands)
            or len(bands) != 1 and bands != list(_BANDS)):
        return None
    band = bands[0] if len(bands) == 1 else 0
    ranks = sorted(meta.get('level_limits', []), key=lambda r: r['_rank'])
    lv1 = meta.get('stats_level1')
    if (not lv1 or len(lv1) != 3 or [v['_rank'] for v in ranks] != [1, 2, 3, 4, 5]
            or any('_cardTypeLinkBonusRate' not in v or '_limitLevel' not in v for v in ranks)):
        return None
    server = meta.get('server', 'jp')
    if server not in {'jp', 'intl'}:
        return None
    release = meta['release']
    expected = _expected_image(f'/assets/{server}/Assets/AddressableResources/SupportCard/{card.id}/snap_full.png', release)
    if card.full_url != expected:
        return None
    limits = [r['_limitLevel'] for r in ranks]
    links = [f"+{(_TYPE_LINK_BASE + r['_cardTypeLinkBonusRate']) / 100:g}%" for r in ranks]
    stats = [['Lv.1', *(f'{v:.2f}%' for v in lv1)],
             [f'Lv.{limits[-1]}', *(f'{v / 100:g}%' for v in (card.performance, card.technic, card.visual))]]
    requests = {'live-card.png': expected}
    skills = []
    icons, levels = meta.get('skill_icons', []), meta.get('skill_levels', [])
    if not card.skills or len(card.skills) != len(icons) or len(icons) != len(levels):
        return None
    for skill, ident, icon, terms in zip(card.skills, skill_ids(card), icons, levels):
        role = {'supportSkill': '演出支援', 'gekisouSupportSkill': '激奏支援'}.get(skill.kind)
        filename = icon.split('/')[-1].split('?')[0]
        if (not role or not re.fullmatch(r'icon_skill_[a-zA-Z0-9_]+\.png', filename)
                or icon != _expected_image(f'/assets/{server}/Assets/AddressableResources/Character/Skill/' + filename, release)):
            return None
        text = [t.get('zh') for t in terms]
        if len(text) != 5 or not all(text) or text[-1] != skill.description:
            return None
        rows = _tier_rows(text, band)
        if not rows:
            return None
        requests['live-' + filename] = icon
        names = skill.localized.get('name', {})
        skills.append(dict(role=role, skillId=ident, name=names.get(locale) or names.get('ja') or skill.name,
                           icon='live-' + filename, description=terms[-1].get(locale) or terms[-1].get('ja') or text[-1], rows=rows))
    events, pools = [], []
    for rel in meta.get('relations', ()):
        ident = int(rel['id'])
        if rel['kind'] == '相关活动':
            record = next((a for a in activities if a.id == ident and a.release == release
                           and a.source_id == meta['source_id']), None)
            if not record or not record.image_url:
                return None
            banner = f'live-event-{ident}.png'
            event = _bonus_event(card, bands, record, banner)
            if not event:
                return None
            event['name'] = rel['name'].get(locale) or rel['name'].get('ja') or record.title
            requests[banner] = record.image_url
            events.append(event)
        elif rel['kind'] == '相关卡池':
            # Catalog conversion links only featured support resources with pickup=True.
            name = rel['name'].get(locale) or rel['name'].get('ja')
            if not name or not rel['image']:
                return None
            banner = f'live-gacha-{ident}.png'
            requests[banner] = rel['image']
            pools.append(dict(id=ident, name=name, banner=banner, role='当期精选'))
    assets = {}
    for key, url in requests.items():
        if not url.startswith(f'https://haneoka.org/assets/{server}/') or not url.endswith('?release=' + release):
            return None
        data = art(url)
        if not data:
            return None
        assets['/live/' + key] = data
    rarity = _RARITY[card.rarity]
    image = f'RarityIconCenter_{rarity}.png'
    region = CURRENT_REGION.get()
    start = max(_LAUNCH, datetime.fromisoformat(card.start_at).astimezone(region.tz).date())
    title = card.localized['title'].get(locale) or card.localized['title'].get('ja') or card.title
    model = dict(id=card.id, bandId=band, bandIds=bands, members=members, title=title, locale=locale,
                 originalTitle=card.localized['title']['ja'], category=_CATEGORIES[meta['acquisition']],
                 startDate=start.strftime('%Y.%m.%d') if server == region.catalog else '—',
                 art='live-card.png', frame=f'frame-{rarity}.png',
                 rarityName=rarity, rarityImage=image, rarity=dict(name=rarity, image=image),
                 attribute=_attribute(card.card_type), ranks=[r['_rank'] for r in ranks], stats=stats,
                 growth=[['等级上限', *limits], ['同属性联动', *links]], skills=skills, events=events,
                 gachas=sorted(pools, key=lambda p: p['id']))
    if locale != 'zh':
        _translate(model, locale)
    return HtmlSheet('support-detail', model, assets, {0: 1280, 1: 1280, 3: 1240}.get(band, 1120), 3)
