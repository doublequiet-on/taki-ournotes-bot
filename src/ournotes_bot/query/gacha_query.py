# L3
# Input: Explicit gacha query and one captured same-region information catalog.
# Output: Catalog selections, UP cards and confirmed activity links for text and images.
# Pos: Query / Deterministic gacha information.
# Effects: None; no model, source fetch, account or QQ calls.
import re
import time
import unicodedata
from dataclasses import replace
from decimal import Decimal
from itertools import groupby

from ..data import normalize, regional_catalog
from ..domain.info_catalog import CardRef, character_options
from ..domain.regions import CURRENT_REGION, REGION_ALIASES
from .character_query import Roster
from .info_filters import POSITIVE_ID, invalid_term, nearest, select, separate_words
from .contracts.info import CardFace, GachaSheet, InfoAnswer, InfoRow, InfoView
from .info_query import (answer, available, card_rows, footer, named_matches, list_view,
                         moment, period, schedule, state, text_value, unavailable)

HELP = ('/查卡池 [区服]  查看开放中的卡池，空档期显示下期或最近结束的卡池\n'
        '/查卡池 [列表/全部/all/历史] [ID、名称、分类、日期或 UP 角色与乐队]\n'
        '例如 /查卡池 星钻 MyGO、/查卡池 灯+爱音、/查卡池 留影卡89')
MODES = {'列表': 'list', '全部': 'list', 'all': 'list', '当前': 'current', '进行中': 'current',
         '开放中': 'current', '最近': 'recent', '历史': 'history', '已结束': 'history',
         '即将开始': 'future', '即将开放': 'future', '未开始': 'future', '尚未开始': 'future', '下期': 'future'}
TITLES = {'list': '卡池列表', 'current': '当前卡池', 'recent': '当前／最近卡池',
          'history': '历史卡池', 'future': '即将开放', 'search': '卡池候选'}
CATEGORY_NAMES = {'stars': '星钻招募', 'ticket': '票券招募', 'ad': '广告招募',
                  'pass': '通行证招募', 'bonus': 'T.G.W 特典', 'other': '其他'}
CATEGORY_ALIASES = {normalize(alias): key for key, label in CATEGORY_NAMES.items()
                    for alias in (key, label, label.removesuffix('招募'))}
CATEGORY_ALIASES.update({'特典': 'bonus', 'tgw': 'bonus', 'tgw特典': 'bonus', 'star': 'stars'})
CARD_TYPES = {'成员卡': 2, '留影卡': 3}
CARD_SELECTOR = re.compile(r'(成员卡|留影卡)(\d*)')


def _up_filters(words, catalog, roster):
    """Spaces separate alternatives. Each + group must occur within one pool."""
    kinds = set()
    groups, keywords = [], []
    cards = [(CardRef(kind, c.id), c.catalog.get('character_ids', ()))
             for kind, collection in ((2, catalog.cards), (3, catalog.support_cards)) for c in collection]
    conjunction = False
    while words:
        first, *tail = words
        if first == '+':
            if not groups or conjunction or not tail:
                raise ValueError('请用 + 连接同一卡池需要同时 UP 的角色、乐队或卡牌。')
            conjunction = True
            words = tail
            continue
        if marker := CARD_SELECTOR.fullmatch(first):
            kind = CARD_TYPES[marker[1]]
            if not marker[2]:
                kinds.add(kind)
                words = tail
                continue
            if not POSITIVE_ID.fullmatch(marker[2]):
                raise ValueError('卡牌 ID 请用正整数。')
            selected = {CardRef(kind, int(marker[2]))}
            words = tail
        else:
            if re.match(r'(成员卡|留影卡)(?:id|[#=\d−-])', first, re.I):
                raise ValueError('卡牌 ID 请用正整数。')
            field = None
            if marker := re.fullmatch(r'(乐队|角色|up)=(.*)', first, re.I):
                field = marker[1] if marker[1] in ('乐队', '角色') else None
                words[0] = marker[2]
            match = roster.prefix(words, field)
            if not match:
                if marker or conjunction or (tail and tail[0] == '+'):
                    raise ValueError(f'无法识别 UP 条件「{first}」。')
                keywords.append(first)
                words = tail
                continue
            stop, _, ids = match
            selected = {ref for ref, appearances in cards if not ids.isdisjoint(appearances)}
            words = words[stop:]
        if not conjunction:
            groups.append([])
        groups[-1].append(selected)
        conjunction = False
    if conjunction:
        raise ValueError('请在 + 后填写角色、乐队或卡牌。')
    return groups, kinds, ' '.join(keywords)


def _matches_up(record, groups, kinds):
    picks = {ref for ref in record.pickup_cards if not kinds or ref.resource_type in kinds}
    return bool(picks) and (not groups or any(all(picks & selected for selected in group) for group in groups))


def _filters(term, catalog):
    term = re.sub(r'\s*=\s*', '=', term)
    term = re.sub(r't\.?g\.?w\.?\s*特典', 'bonus', term, flags=re.I)
    modes, categories = set(), set()
    rest = []
    words = re.sub(r'[,、/]', ' ', term.replace('+', ' + ')).split()
    if not words:
        return modes, categories, (), (), ''
    roster = Roster(character_options(catalog.characters))
    known = roster.terms | CATEGORY_ALIASES.keys() | MODES.keys() | CARD_TYPES.keys()
    for word in separate_words(words, known):
        if word.casefold() in MODES:
            modes.add(MODES[word.casefold()])
        elif category := CATEGORY_ALIASES.get(normalize(word.removeprefix('分类='))):
            categories.add(category)
        elif word.startswith('分类='):
            raise ValueError('卡池分类可用星钻、票券、广告、通行证、特典或其他。')
        elif word.casefold() != 'up':
            rest.append(word)
    if not rest and not categories and not modes and term.strip():
        raise ValueError('请写明 UP 角色、乐队或卡牌。')
    groups, kinds, title = _up_filters(rest, catalog, roster) if rest else ((), (), '')
    return modes, categories, groups, kinds, title


def _faces(catalog, refs):
    return tuple(CardFace(kind, c.id, c.title, c.thumbnail_url, c.rarity, getattr(c, 'card_type', None),
                          c.localized.get('title', {}))
                 for kind, collection in ((2, catalog.cards), (3, catalog.support_cards))
                 for c in collection if CardRef(kind, c.id) in refs)


def _pickup_status(record):
    count = len(set(record.pickup_cards))
    if 'pickup_cards' in record.available_relations:
        return f'已确认 UP 卡 {count} 张' if count else '当前资料没有标记 UP 卡。'
    if count:
        return f'已确认 UP 卡 {count} 张，部分 UP 标记未确认。'
    if 'featured_cards' in record.available_relations:
        return '已收录展示卡，UP 标记未确认。'
    return '当前资料未提供 UP 卡关联。'


def _pool_flags(record):
    flags = []
    if record.limited is not None:
        flags.append('限定标记：' + ('是' if record.limited else '否'))
    if record.display_condition not in (None, 0):
        flags.append('有展示条件，资格以游戏内为准。')
    return tuple(flags)


def _related_events(record, catalog):
    if not available(catalog, 'activities'):
        return ()
    needle = str(record.id)
    return tuple(event for event in catalog.activities
                 if any(fact.gacha_id == needle for section in event.details if section.name == '卡池'
                        for fact in section.facts))


def _percent(rate):
    return f'{(Decimal(str(rate)) * 100).normalize():f}%' if rate is not None else '单卡概率未确认'


def _pool_size(record):
    if 'detail' not in record.available_relations:
        return '未取得同版卡池详情，可抽对象及用券条件未确认。'
    if record.pool_size is None:
        return f'道具 {len(record.items)} 种' if record.items and record.rates else '全池对象未确认。'
    members, total = record.pool_size.members, record.pool_size.total
    rarity = ' SSR' if record.pool_size.all_ssr else ''
    types = [f'{name} {count}' for name, count in (('成员', members), ('留影', total - members)) if count]
    label = '卡牌' if record.items or len(record.prizes) < total else '全池'
    return f'{label} {total} 张{rarity} · ' + ' / '.join(types)


def _limit(item, verb):
    if not item.limit:
        return ' · 不限兑换次数' if verb == '换' else ''
    cycle = {1: '', 2: '每日', 3: '每周', 4: '每月'}.get(item.reset_type, '重置周期未确认，')
    return f' · {cycle}限{verb} {item.limit} 次'


def _ticket(record):
    if record.ticket_id is None:
        return '用券未确认' if record.category == 'ticket' else ''
    kind = '活动奖励券' if record.ticket_from_event else '招募券'
    return f'{kind} #{record.ticket_id}'


RARITIES = {2: 'R', 3: 'SR', 4: 'SSR', 20: 'BD'}


def _draw_rows(record):
    for draw in record.draws:
        currency = '券' if record.category == 'ticket' and record.ticket_id else draw.currency
        currency = {'スター(有償)': '付费星钻', 'スター': '星钻', 'CM': '观看广告'}.get(currency, currency)
        cost = f'{currency} ×{draw.price}' if currency else '消耗未确认'
        if not draw.price and record.category in ('pass', 'ad'):
            cost = '观看广告' if record.category == 'ad' else '通行证特典'
        terms = [f'{draw.count} 抽 · {cost}{_limit(draw, "")}']
        if draw.first_price > 0:
            terms.append(f'首次 {draw.first_price}')
        if draw.points:
            terms.append(f'获 {draw.points} 招募点数')
        if draw.pass_ids:
            terms.append('关联通行证 ' + '/'.join(map(str, draw.pass_ids)))
        if (draw.guarantee_count and draw.guarantee_rarity in RARITIES
                and draw.guarantee_type in (1, 4) and draw.guarantee_count <= draw.count):
            rarity = RARITIES[draw.guarantee_rarity]
            if (draw.count, draw.guarantee_count) == (10, 1) and '10回目は確定枠' in record.slot_rule:
                terms.append(f'第 10 抽保底 {rarity} 以上')
            else:
                terms.append(f'保底 {draw.guarantee_count} 张 {rarity} 以上')
        yield InfoRow('抽取方式', (' · '.join(terms),), draw.currency_image, kind='fact')
    if record.special_draws:
        yield InfoRow('特殊抽法', record.special_draws)


def _ticket_period(pool):
    zone = CURRENT_REGION.get().zone_label
    if pool.notice:
        return f'用券时间　{moment(pool.notice.start_at)} 至 {moment(pool.notice.end_at)}（{zone}）'
    return f'用券至 {moment(pool.end_at)}（{zone}）'


def _exchange_rows(record, catalog):
    for key, products in groupby(record.offers, lambda p: (p.shop_id, p.currency_type,
                                                       (p.notice or p).start_at, (p.notice or p).end_at)):
        shop, kind, start, end = key
        points = kind == 7
        label = '招募点数交换所' if points else 'SP 贴纸交换所'
        yield InfoRow(f'{label} #{shop}', (f'兑换时间　{moment(start)} 至 {moment(end)}（{CURRENT_REGION.get().zone_label}）',))
        for p in products:
            title = {2: '成员卡', 3: '留影卡', 17: '活动限定贴纸', 1: '招募券'}[p.reward_type]
            image = p.image_url
            name = p.title
            if p.reward_type in (2, 3):
                card = card_rows((CardRef(p.reward_type, p.reward_id),), catalog, '')[0]
                image, name = card.image_url, card.display_title
            cost = '招募点数' if points else 'SP 贴纸'
            body = [f'×{p.quantity} · {p.cost} {cost}{_limit(p, "换")}']
            command = ''
            if not points:
                for g in catalog.gachas:
                    if g.category == 'ticket' and g.ticket_id == p.reward_id:
                        if p.ticket_pool_id is not None and g.id != p.ticket_pool_id:
                            continue
                        body.append(f'卡池 #{g.id} · {_ticket_period(g)}')
                        if g.id != record.id:
                            command = f'/查卡池 {g.id}'
                        image = image or g.ticket_image
                        name = name or g.ticket_title
            yield InfoRow(f'{title} #{p.reward_id} {name}'.rstrip(), tuple(body), image, command, kind='fact',
                          image_kind={2: 'portrait', 3: 'wide'}.get(p.reward_type, 'square'),
                          reference=(p.reward_type, p.reward_id))
    if 'partial_sp_links' in record.available_relations:
        yield InfoRow('兑换资料', ('同期有券池详情缺失，SP 券只列已核对的关联。',))
    if 'sp' not in record.available_relations and record.category in ('stars', 'ticket'):
        yield InfoRow('兑换资料', ('未取得同版 SP 贴纸兑换信息。',))
    if record.category == 'stars' and 'points' not in record.available_relations:
        yield InfoRow('招募点数', ('未取得同版点数兑换信息。',))


def _composition(record):
    if not record.rates:
        return
    rows = []
    for rarity, groups in groupby(record.rates, lambda p: p.rarity):
        title = RARITIES.get(rarity, f'稀有度 {rarity}') if rarity else '道具'
        values = [title] if rarity else []
        for group in groups:
            kind = {1: '道具', 2: '成员', 3: '留影'}[group.resource_type]
            unit = '种' if group.resource_type == 1 else '张'
            values.append(f'{kind} {group.count} {unit} {_percent(Decimal(group.weight) / 10000)}')
        rows.append(tuple(values))
    title = '普通位构成' if '10回目は確定枠' in record.slot_rule else '抽取构成'
    yield InfoRow(title, tuple(' · '.join(row) for row in rows), table=tuple(rows))
    for item in record.items:
        yield InfoRow(f'道具 #{item.id} {item.title}', (f'×{item.count} · {_percent(item.rate)}',), item.image_url)


def _prize_rows(record, catalog, show_all):
    if not record.prizes:
        return card_rows(record.pickup_cards, catalog, 'UP')
    prizes = {prize.card: prize for prize in record.prizes}
    refs = sorted(prizes if show_all else record.pickup_cards)
    cards = dict(zip(refs, card_rows(refs, catalog, ''), strict=True))
    rows = []
    for ref in sorted(refs, key=lambda r: (r not in record.pickup_cards, -(prizes[r].rate or 0), r)):
        role = 'UP' if ref in record.pickup_cards else '可抽'
        rate = prizes[ref].rate
        label = f'{role} · {_percent(rate)}'
        if role != 'UP' and record.rates and rate is not None:
            if not rows or rows[-1].tags != ('可抽',) or rows[-1].prize_rate != rate:
                rows.append(InfoRow('可抽 · 每张 ' + _percent(rate), kind='links'))
            label = ''
        rows.append(replace(cards[ref], kind='card' if role == 'UP' else 'links',
                            label=label, tags=(role,), prize_rate=rate,
                            reference=(ref.resource_type, ref.id)))
    return rows


def _detail(record, catalog, now, notes, visual_notes, selection):
    region = CURRENT_REGION.get()
    rows = [InfoRow(f'卡池 ID {record.id}', (*period(record), f'资料状态：{state(record, now)}'),
                    kind='schedule', schedule=schedule(record, now, '卡池'))]
    flags = _pool_flags(record)
    if record.category or flags:
        category = CATEGORY_NAMES.get(record.category)
        facts = (f'卡池分类：{category}',) if category else (
            (f'来源分类：{record.category}',) if record.category else ())
        rows.append(InfoRow('卡池类型与条件', (' · '.join((*facts, *flags)),)))
    if record.category == 'ticket':
        body = [record.ticket_title] if record.ticket_title else []
        if record.ticket_source:
            body.append(record.ticket_source)
        if record.ticket_sale:
            sale = record.ticket_sale
            body.append(f'礼包销售时间　{moment(sale.start_at)} 至 {moment(sale.end_at)}（{region.zone_label}）')
        elif record.ticket_obtain_until:
            body.append(f'可获取至 {moment(record.ticket_obtain_until)}（{region.zone_label}）')
        if record.ticket_id:
            body.append(_ticket_period(record))
        rows.append(InfoRow(_ticket(record), tuple(body), record.ticket_image))
    rows.extend(_draw_rows(record))
    if record.category == 'ticket' and not record.ticket_from_event:
        rows.extend(_exchange_rows(record, catalog))
    size = record.pool_size
    if size:
        show_all = size.total <= 40 or (record.category == 'ticket' and size.all_ssr)
    else:
        show_all = record.category == 'ticket' and len(record.prizes) <= 40
    pool = [_pickup_status(record)]
    if size and len(record.prizes) < size.total:
        pool.append(f'卡牌详情不完整，当前可核对 {len(record.prizes)} 张。')
    if size and not show_all and record.pickup_cards:
        pool.append('下方仅列 UP 卡。')
    if size and show_all and not record.items and len(record.prizes) == size.total and all(p.rate is not None for p in record.prizes):
        total = sum(Decimal(str(p.rate)) for p in record.prizes)
        if total != 1:
            pool.append(f'按资料原值显示，单卡概率合计 {_percent(total)}。')
    rows.append(InfoRow(_pool_size(record), tuple(pool)))
    rows.extend(_composition(record))
    rows.extend(_prize_rows(record, catalog, show_all))
    if record.category != 'ticket' or record.ticket_from_event:
        rows.extend(_exchange_rows(record, catalog))
    description = text_value(record.description)
    if description:
        rows.append(InfoRow('卡池说明', (description,)))
    events = _related_events(record, catalog)
    rows.extend(InfoRow(f'关联活动 · {event.title}', (f'活动 ID {event.id}', *period(event)),
                        image_url=event.image_url, image_kind='wide', command=f'/查活动 {event.id}', kind='links')
                for event in events)
    refs = set(record.pickup_cards)
    if show_all:
        refs.update(prize.card for prize in record.prizes)
    refs.update(CardRef(p.reward_type, p.reward_id) for p in record.offers if p.reward_type in (2, 3))
    faces = _faces(catalog, refs)
    tickets = tuple(g for g in catalog.gachas if g.category == 'ticket' and any(
        p.currency_type == 1 and g.ticket_id == p.reward_id and p.ticket_pool_id in (None, g.id)
        for p in record.offers))
    sheet = GachaSheet((record,), '', catalog.cache_state == 'stale', faces, events, tickets, show_all, region.code,
                       selection.date_label, selection.missing)
    subtitle = f'{region.label} · 卡池详情' + (f' · {selection.date_label}' if selection.date_label else '')
    return answer((InfoView(record.title, subtitle, record.image_url, tuple(rows),
                            notes, 'detail', presentation='gacha', visual_footer=visual_notes, gacha_sheet=sheet),))


def _list_row(record, now):
    category = CATEGORY_NAMES.get(record.category, record.category or '分类未确认')
    flags = () if record.limited is None else ('限定' if record.limited else '非限定',)
    picks = tuple(f'{name} ID ' + '、'.join(map(str, ids)) for name, kind in CARD_TYPES.items()
                  if (ids := sorted({ref.id for ref in record.pickup_cards if ref.resource_type == kind})))
    up = (InfoRow('UP', picks, kind='fact'),) if picks else ()
    return InfoRow(record.title, (f'卡池 ID {record.id}', *period(record), f'资料状态：{state(record, now)}'),
                   record.image_url, f'/查卡池 {record.id}', image_kind='wide', kind='banner',
                   schedule=schedule(record, now, '卡池'),
                   children=(InfoRow('分类', (' · '.join((category, *flags)),), kind='fact'), *up))


def execute_gacha(query, repository, *, now=None):
    tokens = query.strip().split(None, 1)
    region = CURRENT_REGION.get()
    token = unicodedata.normalize('NFKC', tokens[0]).casefold() if tokens else ''
    if token in REGION_ALIASES:
        if REGION_ALIASES[token] != region.code:
            return InfoAnswer('请一次指定一个区服。\n' + HELP, 'invalid_arguments')
        tokens = tokens[1].split(None, 1) if len(tokens) == 2 else []
    term = ' '.join(tokens)
    if invalid_term(term):
        return InfoAnswer(HELP, 'invalid_arguments')
    catalog = regional_catalog(repository.capture_catalog())
    if not available(catalog, 'gachas'):
        return unavailable('卡池')
    now = time.time() if now is None else now
    try:
        selection = select(term, catalog.gachas, now, '卡池')
        modes, categories, groups, kinds, title = _filters(selection.words, catalog)
        title = ' '.join(filter(None, (selection.title, title)))
        if title and not normalize(title):
            return InfoAnswer(HELP, 'invalid_arguments')
    except ValueError as exc:
        return InfoAnswer(str(exc) + '\n' + HELP, 'invalid_arguments')
    records = selection.records
    if title:
        records = named_matches(records, title)
    if kinds or groups:
        records = tuple(r for r in records if _matches_up(r, groups, kinds))
    mode = next(iter(modes)) if len(modes) == 1 else 'list' if modes else 'search'
    if not term:
        records = nearest(records, now)
        mode = {'时间窗内': 'current', '尚未开始': 'future', '已结束': 'recent'}.get(
            state(records[0], now) if records else '', 'current')
    elif 'recent' in modes:
        if len(modes) != 1:
            return InfoAnswer(HELP, 'invalid_arguments')
        records = nearest(records, now, upcoming=False)
    elif modes - {'list'}:
        allowed = {label for key, label in (('history', '已结束'), ('current', '时间窗内'), ('future', '尚未开始'))
                   if key in modes}
        records = tuple(r for r in records if state(r, now) in allowed)
    unknown_category = 0
    if categories:
        unknown_category = sum(r.category not in CATEGORY_NAMES for r in records)
        records = tuple(r for r in records if r.category in categories)
    time_note = '展示条件与实际抽取资格以游戏内为准。'
    notes = (*footer(catalog), *selection.missing, time_note)
    visual_notes = (*footer(catalog, diagnostics=False), time_note)
    unknown = sum((r.notice or r).end_at is None or (r.notice or r).start_at is None for r in catalog.gachas)
    if mode in {'current', 'recent', 'history', 'future'} and unknown:
        coverage = f'另有 {unknown} 个卡池的开放时间资料不完整，可按 ID 或名称查询。'
        notes += (coverage,)
        visual_notes += (coverage,)
    if unknown_category:
        coverage = f'另有 {unknown_category} 个卡池的分类未确认。'
        notes += (coverage,)
        visual_notes += (coverage,)
    if not records:
        label = '当前时间窗内没有符合条件的卡池。' if mode == 'current' else '没有找到符合条件的卡池。'
        return answer((InfoView(f'{region.label} · 卡池', label, footer=(*notes, HELP)),), 'no_results')
    if len(records) == 1 and term and (modes != {'list'} or categories or groups or kinds or title
                                       or selection.date_label or selection.id_label):
        return _detail(records[0], catalog, now, notes, visual_notes, selection)

    rows = (_list_row(record, now) for record in records)
    subtitle = f'共 {len(records)} 个 · {region.zone_label}'
    if categories:
        subtitle += ' · ' + '、'.join(label for key, label in CATEGORY_NAMES.items() if key in categories)
    if selection.id_label:
        subtitle += f' · ID {selection.id_label}'
    if selection.date_label:
        subtitle += f' · {selection.date_label}'
    view = list_view(f'{region.label} · {TITLES[mode]}', rows, subtitle=subtitle, notes=notes,
                     presentation='gacha', visual_footer=visual_notes)
    heading = {'list': '卡池', 'recent': '最近卡池'}.get(mode, TITLES[mode])
    if mode == 'recent' and state(records[0], now) == '已结束':
        heading = '最近结束'
    faces = _faces(catalog, {ref for pool in records for ref in pool.pickup_cards})
    sheet = GachaSheet(records, heading, catalog.cache_state == 'stale', faces, region=region.code,
                       date_label=selection.date_label, missing=selection.missing)
    return answer((replace(view, gacha_sheet=sheet),))
