# L3
# Input: Selected regional publication, static event filters or current-event request.
# Output: Current/recent activity and static event facts shared by text and images.
# Pos: Query / Deterministic activity information; see L2-2.md.
# Effects: Reads event metadata and local history identities only. No score, model or QQ calls.
import time
import math
import re
import unicodedata
from datetime import datetime, timezone, timedelta
from dataclasses import replace

from ..data import normalize
from ..domain.info_catalog import ACTIVITY_ATTRIBUTES, CHALLENGE_EVENT, TRIAL_EVENT
from ..domain.regions import CURRENT_REGION, REGIONS
from .entity_lexicon import band_name_variants, character_name_variants, information_alias_entries, information_alias_targets
from .contracts.info import ActivitySheet, CalendarTime, InfoAnswer, InfoRow, InfoSchedule, InfoView
from .event_cutoff_query import SERVER_ALIASES, event_status
from .gacha_query import CATEGORY_NAMES
from .info_query import (answer, available, card_rows, footer, named_matches,
                         list_view, moment, period, schedule, state, text_value, unavailable)
from ..sources.moenotes_events import SERVERS, SourceError, display_time, event_ranking_format, zone_label

HELP = (
    '/查活动：主服活动列表；可直接加 ID 2到5、MyGO、红,蓝 等条件\n'
    '/查活动 [区服] ID或名称：活动详情\n'
    '/查活动 [jp/hk/kr/en] 当前或最近：实时活动'
)
RETIRED_SECTIONS = {'加成', '奖励', '任务', '卡池'}
ACTIVITY_TYPE_NAMES = {CHALLENGE_EVENT: '挑战演出活动', TRIAL_EVENT: '演出试炼'}
ACTIVITY_TYPE_ALIASES = {
    normalize(name): ident for ident, names in (
        (CHALLENGE_EVENT, ('挑战演出', '挑战演出活动', '挑戰演出', '挑戰演出活動', '挑战Live', '挑戰Live',
                           'Challenge Live', 'Challenge Live event', 'チャレンジライブ', 'チャレンジライブイベント')),
        (TRIAL_EVENT, ('演出试炼', '试炼演出', '演出試煉', '試煉演出', '演出试炼活动', '演出試煉活動')),
    ) for name in names
}
FILTER_SEPARATOR = re.compile(r'[,，、/／]')
POSITIVE_ID = re.compile(r'[1-9][0-9]{0,15}')
FILTER_MARKER = re.compile(
    r'(?<!\S)(乐队|角色|属性|颜色|类型(?:\s*id)?)(?:\s*[=＝]\s*|\s+|(?=[\d+\-−])|$)'
    r'|(?<!\S)([^\s=＝]+)\s*[=＝]\s*', re.I)
DETAIL_HINT = '加成、奖励卡和关联卡池已合入活动详情。请用 /查活动 2 或 /查活动 当前。'
NUMERIC_EXPRESSION = re.compile(r'[+\-−]?\s*\d+(?:\s*[-−–—~～至到]\s*[+\-−]?\d+|\.\d+)?')
_ID_FIELD = r'(?:活动\s*)?id'
_ID_NUMBER = r'[+\-−]?[0-9]+(?:\.[0-9]+)?'
ID_CONDITION = re.compile(
    rf'(?<!\S)(?:{_ID_FIELD}\s*(?:=\s*)?)?(?:(?P<low>{_ID_NUMBER})\s*[-−–—~～至到]\s*(?P<high>{_ID_NUMBER})'
    rf'|(?P<op>>=|<=|>|<|≥|≤|大于|小于|至少|至多)\s*(?P<bound>{_ID_NUMBER})'
    rf'|(?P<suffix_bound>{_ID_NUMBER})\s*(?P<suffix>以上|以下))(?=\s|$)'
    rf'|(?<!\S){_ID_FIELD}\s*(?:=\s*)?(?P<single>{_ID_NUMBER})(?=\s|$)', re.I)
ID_FIELD_TOKEN = re.compile(rf'(?<!\S){_ID_FIELD}(?=\s|[=<>≥≤\d+\-−]|$)', re.I)
ID_OPERATORS = {'>=': '>=', '≥': '>=', '以上': '>=', '至少': '>=', '<=': '<=', '≤': '<=',
                '以下': '<=', '至多': '<=', '>': '>', '大于': '>', '<': '<', '小于': '<'}


def _end_reminder(record):
    return '记得及时清 CP，别留到活动结束啦。' if record.event_type_id == CHALLENGE_EVENT else ''


def _type_label(event_type_id):
    name = ACTIVITY_TYPE_NAMES.get(event_type_id)
    if name:
        return f'{name}（类型 ID {event_type_id}）'
    return '活动类型未获取' if event_type_id is None else f'活动类型 ID {event_type_id}（类型名称未确认）'


def _ranking_label(modes):
    if modes is None:
        return '开放榜制未获取'
    return '开放：' + '、'.join(modes) if modes else '本期不设排行榜'


def detail_rows(record, section='', *, gacha_ids=(), preview_only=False):
    result = []
    if not section and hasattr(record, 'event_type_id'):
        modes = () if record.ranking_modes == () else (_ranking_label(record.ranking_modes),)
        result.append(InfoRow('活动类型与榜制', (_type_label(record.event_type_id), *modes)))
    for group in record.details:
        if section and group.name != section:
            continue
        facts = tuple(f for f in group.facts if f.preview) if preview_only else group.facts
        grouped = {}
        for fact in facts:
            command = f'/查卡池 {fact.gacha_id}' if fact.gacha_id and fact.gacha_id in gacha_ids else ''
            body = fact.lines
            if fact.gacha_category:
                body += (CATEGORY_NAMES.get(fact.gacha_category, fact.gacha_category),)
            if fact.gacha_start_at or fact.gacha_end_at:
                body += (f'{moment(fact.gacha_start_at)} 至 {moment(fact.gacha_end_at)}（{CURRENT_REGION.get().zone_label}）',)
            refs = ()
            if (fact.card_only and fact.reference and fact.table
                    and all(len(line) == 6 and line[0] != '加成效果未确认' for line in fact.table)):
                key = fact.reference[0], fact.table
                if key in grouped:
                    index = grouped[key]
                    row = result[index]
                    refs = (*row.bonus_refs, fact.reference)
                    title = fact.group + ' ' + '、'.join(f'#{ident}' for _, ident in refs)
                    result[index] = replace(row, title='加成 · ' + title, bonus_refs=refs, reference=None,
                                            icons=(*row.icons, fact.image_url))
                    continue
                grouped[key] = len(result)
                refs = (fact.reference,)
            result.append(InfoRow(f'{group.name} · {fact.title}', body, image_url=fact.image_url,
                                  command=command, kind='bonus' if group.name == '加成' else 'row',
                                  table=fact.table, image_kind=fact.image_kind, group=fact.group,
                                  reference=fact.reference, bonus_refs=refs, label=fact.reward_label, icons=(fact.image_url,) if refs else ()))
        if group.name == '任务' and record.event_type_id == TRIAL_EVENT and not group.facts:
            result.append(InfoRow('试炼目标', ('逐项条件与达成奖励暂未收录，请在活动页查看。',)))
        elif not group.complete:
            result.append(InfoRow(group.name, ('关联资料不完整，缺失部分尚未获取。',)))
        elif not group.facts and group.name not in ('奖励', '卡池'):
            result.append(InfoRow(group.name, ('没有已收录条目。',)))
    if not record.details or section and not any(group.name == section for group in record.details):
        result.append(InfoRow('详情资料', ('当前缓存尚未收录该项明细。',)))
    return tuple(result)


def overview_rows(record, related, *, gacha_ids=(), total_command=''):
    def card_id(row):
        return (('成员卡' if row.reference[0]==2 else '留影卡')+f' ID {row.reference[1]}',) if row.reference else ()
    bonus_rows = detail_rows(record, '加成')
    previews = detail_rows(record, '奖励', preview_only=True)
    pool_rows = detail_rows(record, '卡池', gacha_ids=gacha_ids)
    bonus_groups={}
    for section in record.details:
        if section.name!='加成':continue
        for fact in section.facts:bonus_groups.setdefault(fact.group or '其他加成',[]).append(fact)
    summaries=[]
    order={'指定成员卡':0,'指定留影卡':1,'指定乐队':2,'指定角色':3,'指定属性':4}
    for role in sorted(bonus_groups,key=lambda role:order.get(role,5)):
        facts=bonus_groups[role]
        values={}
        for fact in facts:
            for label,low,high in fact.bonus_ranges:
                old=values.get(label,(low,high));values[label]=(min(old[0],low),max(old[1],high))
        labels = {'活动 PT 加成': 'PT', '徽章加成': '徽章', '活动道具加成': '活动道具', '战力加成': '战力'}
        targets = ()
        if record.event_type_id == TRIAL_EVENT:
            if '活动 PT 加成' in values or '徽章加成' in values:
                values = {name: bounds for name, bounds in values.items() if name in ('活动 PT 加成', '徽章加成')}
            if role == '指定乐队':
                targets = tuple(dict.fromkeys(f.bonus_band_names[0] for f in facts if f.bonus_band_names))
            elif role == '指定属性':
                targets = tuple(dict.fromkeys(ACTIVITY_ATTRIBUTES[f.bonus_attribute] for f in facts if f.bonus_attribute))
        body=' · '.join(labels.get(label,label)+' '+(f'+{low:g}%' if low==high else f'+{low:g}～{high:g}%')
                        for label,(low,high) in values.items()) or '数值未确认'
        if targets:
            body = '、'.join(targets) + ' · ' + body
        if values and any(len(f.bonus_ranges)<len(f.table) for f in facts):body+='（部分数值未获取）'
        pictures=tuple(dict.fromkeys(f.image_url for f in facts if f.image_url and not f.reference))
        summaries.append(InfoRow(role,(body,),icons=pictures,
            children=tuple(InfoRow(f.title) for f in facts)))
    bonus_notes = tuple(value for row in bonus_rows if row.kind != 'bonus' for value in row.body)
    bonus_hint = ('成员卡加成计入 PT，留影卡加成计入徽章。各档数值见下方明细。'
                  if record.event_type_id == TRIAL_EVENT else '完整档位见下方。')
    bonuses = (InfoRow('活动加成', (bonus_hint, *bonus_notes), kind='bonus-summary',
                       group='加成', children=tuple(summaries)),) if summaries else bonus_rows
    full_bonuses = tuple(row for row in bonus_rows if row.kind == 'bonus') if summaries else ()
    shown = {r.reference for r in related if r.kind == 'card' and r.reference}
    reward_groups = {}
    rewards = []
    for row in previews:
        if not row.group:
            if row.title == '奖励':
                rewards.append(replace(row, title='活动奖励'))
            continue
        if row.reference and row.reference in shown:
            continue
        key = row.reference or (row.title, row.image_url)
        reward_groups.setdefault(row.group, {})[key] = replace(row, body=card_id(row))
    for label, entries in reward_groups.items():
        rewards.append(InfoRow(label, kind='gallery', children=tuple(entries.values())))
    boards = []
    modes = record.ranking_modes
    if total_command and '挑战歌曲总榜' not in (modes or ()):
        modes = (*(modes or ()), '挑战歌曲总榜')
    if modes != ():
        boards.append(InfoRow('开放榜', (_ranking_label(modes),), command=total_command, group='榜单'))
    pools = tuple(replace(row, kind='recruitment') if row.group == '关联卡池' else row
                  for row in pool_rows if row.group == '关联卡池' or row.title == '卡池')
    return (InfoRow('活动类型', (_type_label(record.event_type_id),)), *bonuses, *full_bonuses,
            *tuple(row for row in related if row.kind != 'song'), *rewards,
            *tuple(row for row in related if row.kind == 'song'), *boards, *pools)


def _related_rows(record, catalog, *, challenge_song_ids=(), include_songs=True):
    cards = {}
    notes = []
    roles = (('bonus_cards', '指定加成卡'), ('reward_cards', '卡牌奖励'), ('pickup_cards', '活动展示卡'))
    if not include_songs and 'reward_cards' not in record.available_relations:
        notes.append('卡牌奖励关联不完整；这里只列已确认的卡牌。')
    for field, label in roles if include_songs else ():
        for ref in getattr(record, field):
            if field == 'reward_cards' and ref in record.pt_cards:
                continue
            labels=cards.setdefault(ref,[])
            if label not in labels:labels.append(label)
        if field not in record.available_relations:
            notes.append(label+'关联不完整；这里只列已确认的卡牌。')
    for refs, label in ((record.pt_cards, 'PT'), (record.exchange_cards, '兑换')):
        for ref in refs:
            cards.setdefault(ref, []).append(label)
    tags={'指定加成卡':'加成','卡牌奖励':'奖励','活动展示卡':'展示','PT':'PT','兑换':'兑换'}
    rows = [replace(row, label=' · '.join(cards[ref]), tags=tuple(tags[label] for label in cards[ref]),
                    reference=(ref.resource_type, ref.id))
            for ref, row in zip(sorted(cards), card_rows(cards, catalog, ''), strict=True)]
    if notes:rows.append(InfoRow('关联资料说明',tuple(notes)))
    if not include_songs:
        return tuple(rows)
    songs = {song.id: song for song in catalog.songs}
    for ident in dict.fromkeys(record.song_ids):
        if str(ident) in challenge_song_ids or any(song.id == ident for song in (*record.trial_songs, *record.challenge_songs)):
            continue
        song = songs.get(ident)
        rows.append(InfoRow(song.title if song else f'歌曲 ID {ident}',
                            (f'歌曲 ID {ident}',),
                            song.jacket_url if song else '', f'/查曲 {ident}', '关联歌曲',kind='song'))
    return tuple(rows)


def _list_facts(record):
    rows = []
    if record.event_type_id is not None:
        rows.append(InfoRow('活动类型', (_type_label(record.event_type_id),), kind='fact'))
    effects = next((group.facts for group in record.details if group.name == '加成'), ())
    for label, field in (('加成乐队', 'bonus_band_names'), ('加成属性', 'bonus_attribute')):
        targets = {}
        for fact in effects:
            value = getattr(fact, field)
            if value:
                title = value[0] if field == 'bonus_band_names' else ACTIVITY_ATTRIBUTES[value]
                targets[title] = fact.image_url
        if targets:
            rows.append(InfoRow(label, (label + ' · ' + '、'.join(targets),), kind='fact',
                                icons=tuple(icon for icon in targets.values() if icon)))
    return tuple(rows)


def _track_row(song, record, server, live=None):
    trial = record.event_type_id == TRIAL_EVENT
    label = '试炼曲' if trial else '挑战歌曲'
    body = list(live.body) if live else [f'歌曲 ID {song.id}']
    body.append(('试炼' if trial else '活动') + ' · ' + ACTIVITY_ATTRIBUTES.get(song.attribute, '属性未确认'))
    if song.regular_attribute and song.regular_attribute != song.attribute:
        body.append('常规 · ' + ACTIVITY_ATTRIBUTES[song.regular_attribute])
    if song.levels:
        body.append(' · '.join(f'{name} {level:g}' for name, level in song.levels))
    if song.published_at and record.start_at is not None and song.published_at > record.start_at:
        opened = display_time(round(song.published_at * 1000), server)[:-3]
        body.append(f'常规开放 {opened}（{zone_label(server)}）')
    return InfoRow(song.title, tuple(body), song.image_url or (live.image_url if live else ''),
                   f'/查曲 {song.id}' if server == 'jp' else f'/查曲 {server} {song.id}', label, kind='links', song_id=song.id)


def _activity_answer(view, record, server):
    if record is None:
        return answer((view,))
    tracks = record.trial_songs or record.challenge_songs
    if not tracks and record.event_type_id != TRIAL_EVENT:
        return answer((view,))
    rows = list(view.rows)
    index = next((i for i, row in enumerate(rows) if row.kind in ('song', 'recruitment') or row.group == '榜单'), len(rows))
    music = []
    if record.event_type_id == TRIAL_EVENT:
        music.append(InfoRow('试炼曲', ('消耗 LIVE BOOST', '全部目标达 Lv.10 解锁 EX',
                                        '个人总分为三曲各自最高分之和' if len(tracks) == 3 else '个人总分按各试炼曲最高分之和计算')))
        if not tracks:
            music.append(InfoRow('试炼曲资料未获取'))
    for song in tracks:
        live = next((row for row in rows if row.kind == 'song' and row.song_id == song.id), None)
        music.append(_track_row(song, record, server, live))
        if live:
            rows.remove(live)
    rows[index:index] = music
    return answer((replace(view, rows=tuple(rows)),))


def _target_filter(values, kind, variants):
    names = set()
    for value in values:
        names.update(variants(value))
        for group, target in information_alias_targets(value):
            if group == kind:
                names.update(variants(target))
    return names


def _matched_targets(facts, field, names, variants):
    matches = []
    for fact in facts:
        titles = getattr(fact, field)
        if any(variants(title) & names for title in titles):
            matches.append(titles[0])
    return tuple(dict.fromkeys(matches))


def _short_filter_names(catalog):
    bands, characters = set(), set()
    for person in getattr(catalog, 'characters', ()):
        bands.update(name for name in (person.band, *person.band_names.values()) if name)
        characters.update(name for name in (person.name, *person.names.values()) if name)
    for record in catalog.activities:
        for section in record.details:
            if section.name == '加成':
                for fact in section.facts:
                    bands.update(fact.bonus_band_names)
                    characters.update(fact.bonus_character_names)
    variants = {'band': band_name_variants, 'character': character_name_variants}
    known = {
        'band': {variant for name in bands for variant in band_name_variants(name)},
        'character': {variant for name in characters for variant in character_name_variants(name)},
    }
    # An alias is usable only if its target exists in this captured catalog.
    aliases = {'band': set(), 'character': set()}
    for kind, alias, target in information_alias_entries():
        if variants[kind](target) & known[kind]:
            aliases[kind].add(normalize(alias))
    names = {}
    for kind, field in (('band', '乐队'), ('character', '角色')):
        for name in known[kind] | aliases[kind]:
            if name:
                names.setdefault(name, set()).add(field)
    for name in ACTIVITY_ATTRIBUTES.values():
        for spelling in (name, name[0], name.translate(str.maketrans('红蓝绿黄', '紅藍綠黃')),
                         name[0].translate(str.maketrans('红蓝绿黄', '紅藍綠黃'))):
            names.setdefault(spelling, set()).add('属性')
    for name in ACTIVITY_TYPE_ALIASES:
        names.setdefault(name, set()).add('类型')
    return names


def _filter_prefix(words, names, longest, field=None):
    match = None
    for stop in range(1, len(words) + 1):
        value = normalize(' '.join(words[:stop]))
        parts = FILTER_SEPARATOR.split(value)
        if len(parts[-1]) > longest:
            break
        options = [names.get(part, set()) | ({'类型'} if field == '类型' and POSITIVE_ID.fullmatch(part) else set())
                   for part in parts]
        fields = set.intersection(*options)
        if fields and (field is None or field in fields):
            match = (stop, fields)
    return match


def _read_activity_filters(term, catalog, mode):
    if not term or unicodedata.normalize('NFKC', term).isdecimal():
        return term, {}
    needle = normalize(term)
    if mode != 'list' and any(needle == normalize(name) for record in catalog.activities
                             for name in (record.title, *record.names.values()) if name):
        return term, {}
    markers = tuple(FILTER_MARKER.finditer(term))
    if not markers and mode != 'list' and named_matches(catalog.activities, term):
        return term, {}
    if markers and all(marker[1] is None for marker in markers) and mode == 'search':
        return term, {}
    names = _short_filter_names(catalog)
    longest = max(map(len, names), default=0)
    filters = {}
    title = []

    def add(field, value):
        values = tuple(part.strip() for part in FILTER_SEPARATOR.split(value))
        if field in filters or any(not normalize(part) for part in values):
            raise ValueError('每类条件请写一组值，多选用逗号分隔，例如 红,蓝。')
        filters[field] = values

    def read_bare(words, *, allow_title=False):
        while words:
            match = _filter_prefix(words, names, longest)
            if not match:
                if allow_title and not filters and not FILTER_SEPARATOR.search(words[0]):
                    title.append(words[0])
                    words = words[1:]
                    continue
                raise ValueError(f'无法识别筛选条件「{words[0]}」。')
            stop, fields = match
            if len(fields) != 1:
                raise ValueError(f'「{" ".join(words[:stop])}」可指多个条件，请在前面写明乐队、角色或属性。')
            add(next(iter(fields)), ' '.join(words[:stop]))
            words = words[stop:]

    read_bare(term[:markers[0].start()].split() if markers else term.split(), allow_title=True)
    for marker, next_marker in zip(markers, (*markers[1:], None)):
        if marker[1] is None:
            raise ValueError(f'未知筛选条件「{marker[2]}」。')
        field = ''.join(marker[1].casefold().split()).replace('颜色', '属性').replace('类型id', '类型')
        words = term[marker.end():next_marker.start() if next_marker else len(term)].split()
        match = _filter_prefix(words, names, longest, field)
        stop = match[0] if match else len(words)
        value = ' '.join(words[:stop])
        if not match and FILTER_SEPARATOR.search(value):
            raise ValueError(f'无法识别「{value}」中的全部{field}选项。')
        add(field, value)
        read_bare(words[stop:])
    return ' '.join(title), filters


def _read_activity_id(term):
    text = unicodedata.normalize('NFKC', term)
    type_spans = tuple((marker.start(), marker.end()) for marker in FILTER_MARKER.finditer(text)
                       if marker[1] and marker[1].startswith('类型'))
    matches = tuple(match for match in ID_CONDITION.finditer(text)
                    if not any(start <= match.start() <= end for start, end in type_spans))
    if len(matches) > 1:
        raise ValueError('一次查询请指定一个活动 ID、区间或上下限。')
    protected = (*type_spans, *(match.span() for match in matches))
    if any(not any(start <= marker.start() < end for start, end in protected)
           for marker in ID_FIELD_TOKEN.finditer(text)):
        raise ValueError('活动 ID 条件用正整数，例如 ID 2到5 或 ID>=2。')
    if not matches:
        return term, None

    match = matches[0]
    remainder = (text[:match.start()] + ' ' + text[match.end():]).strip()
    if match['low']:
        low, high = match['low'], match['high']
        if not POSITIVE_ID.fullmatch(low) or not POSITIVE_ID.fullmatch(high) or int(low) > int(high):
            raise ValueError('活动 ID 区间需要两个正整数，且起点不能大于终点。')
        return remainder, (int(low), int(high), f'{low}到{high}')
    number = match['bound'] or match['suffix_bound'] or match['single']
    if not POSITIVE_ID.fullmatch(number):
        raise ValueError('活动 ID 条件需要正整数。')
    value = int(number)
    if match['single']:
        return remainder, (value, value, number)
    operator = ID_OPERATORS[match['op'] or match['suffix']]
    lower = value + (operator == '>') if operator.startswith('>') else None
    upper = value - (operator == '<') if operator.startswith('<') else None
    return remainder, (lower, upper, operator + number)


def _invalid_id_term(term):
    literal = unicodedata.normalize('NFKC', term)
    return not literal.isdecimal() and (normalize(term).isdecimal() or NUMERIC_EXPRESSION.fullmatch(literal))


def _total_command(event):
    if event_ranking_format(event).total_enabled is not True:
        return ''
    server = 'hk' if event.server == 'tw' else event.server
    return f'/查榜线 {server} 锁定活动{event.event_id} 总榜'


def _record_total_command(record, repository, now, server):
    if ('挑战歌曲总榜' not in (record.ranking_modes or ()) or record.start_at is None
            or record.end_at is None or (record.notice or record).start_at > now):
        return ''
    source = getattr(repository, 'event_cutoffs', None)
    totals = getattr(source, 'total_rankings', None)
    if totals is None:
        return ''
    start, end = round(record.start_at * 1000), round(record.end_at * 1000)
    try:
        if (record.notice or record).end_at > now:
            with source.foreground():
                event = source.event(server, source.deadline())
            if (event.event_id, event.start_ms, event.end_ms) == (str(record.id), start, end):
                return _total_command(event)
        else:
            candidates = [e for e in totals.history.events(server) if e.event_id == str(record.id)]
            if len(candidates) == 1 and (candidates[0].start_ms, candidates[0].end_ms) == (start, end):
                return f'/查榜线 {server} id{record.id} 总榜'
    except SourceError:
        return ''
    return ''


def _static(query, repository, now):
    region = CURRENT_REGION.get()
    offset = SERVERS[region.code][1]
    mode, term = 'search', query
    head, *tail = query.split(None, 1)
    if head in {'列表', '全部', '历史'}:
        mode = 'history' if head == '历史' else 'list'
        term = tail[0] if tail else ''

    try:
        term, id_filter = _read_activity_id(term)
    except ValueError as exc:
        return InfoAnswer(str(exc), 'invalid_arguments')
    if mode == 'search' and not term and id_filter and id_filter[2].isdecimal():
        term, id_filter = id_filter[2], None
    if _invalid_id_term(term):
        return InfoAnswer('活动 ID 请使用完整正整数，例如 /查活动 2。', 'invalid_arguments')
    if term and not normalize(term):
        return InfoAnswer(HELP, 'invalid_arguments')
    catalog = repository.capture_catalog()
    if not available(catalog, 'activities'):
        return unavailable('活动')
    try:
        term, filters = _read_activity_filters(term, catalog, mode)
    except ValueError as exc:
        return InfoAnswer(str(exc) + '\n' + HELP, 'invalid_arguments')
    if _invalid_id_term(term):
        return InfoAnswer('活动 ID 请使用完整正整数，例如 /查活动 2。', 'invalid_arguments')
    if filters or id_filter:
        mode = 'list' if mode == 'search' else mode
    elif mode == 'list' and term:
        return InfoAnswer(HELP, 'invalid_arguments')
    attributes = set()
    colors = {alias: ident for ident, name in ACTIVITY_ATTRIBUTES.items() for alias in (name, name[0])}
    for value in filters.get('属性', ()):
        color = unicodedata.normalize('NFKC', value).translate(str.maketrans('紅藍綠黃', '红蓝绿黄'))
        if color not in colors:
            return InfoAnswer('未知加成属性，可用红色、蓝色、绿色、黄色、紫色。', 'invalid_arguments')
        attributes.add(colors[color])
    if attributes:
        filters['属性'] = tuple(ACTIVITY_ATTRIBUTES[ident] for ident in sorted(attributes))
    type_ids = set()
    for value in filters.get('类型', ()):
        literal = unicodedata.normalize('NFKC', value)
        type_id = int(literal) if POSITIVE_ID.fullmatch(literal) else ACTIVITY_TYPE_ALIASES.get(normalize(value))
        if type_id is None:
            return InfoAnswer('未知活动类型，可用「挑战演出」「演出试炼」或活动类型 ID，例如 类型2。', 'invalid_arguments')
        type_ids.add(type_id)
    if type_ids:
        filters['类型'] = tuple(ACTIVITY_TYPE_NAMES.get(ident, f'ID {ident}') for ident in sorted(type_ids))
    band_names = _target_filter(filters.get('乐队', ()), 'band', band_name_variants)
    character_names = _target_filter(filters.get('角色', ()), 'character', character_name_variants)
    records = catalog.activities
    if mode == 'history':
        records = tuple(r for r in records if state(r, now) == '已结束')
    if id_filter:
        lower, upper, label = id_filter
        records = tuple(record for record in records
                        if (lower is None or lower <= record.id) and (upper is None or record.id <= upper))
    if term:
        records = named_matches(records, term)
    matches = {}
    incomplete = 0
    if filters:
        for record in records:
            if type_ids and record.event_type_id is not None and record.event_type_id not in type_ids:
                continue
            bonus = next((group for group in record.details if group.name == '加成'), None)
            facts = bonus.facts if bonus else ()
            bands = _matched_targets(facts, 'bonus_band_names', band_names, band_name_variants)
            characters = _matched_targets(facts, 'bonus_character_names', character_names, character_name_variants)
            matched_colors = attributes.intersection(fact.bonus_attribute for fact in facts)
            unmatched = {field for field, selected, found in (
                ('乐队', band_names, bands), ('角色', character_names, characters),
                ('属性', attributes, matched_colors),
            ) if selected and not found}
            if bonus and bonus.complete and unmatched - bonus.unresolved_filters:
                continue
            if unmatched or (type_ids and record.event_type_id is None):
                incomplete += 1
                continue
            matches[record.id] = ('加成角色 · ' + '、'.join(characters),) if characters else ()
        records = tuple(record for record in records if record.id in matches)
    records = tuple(sorted(records, key=lambda r: (r.start_at is not None, (r.notice or r).start_at or 0, r.id),
                           reverse=True))
    notes = footer(catalog)
    filter_labels = [f'{key} {"、".join(values)}' for key, values in filters.items()]
    if id_filter:
        filter_labels.insert(0, f'活动 ID {label}')
    filter_text = ' · '.join(filter_labels)
    coverage = f'另有 {incomplete} 期资料不足，无法判断是否匹配。' if incomplete else ''
    if not records:
        message = '没有找到符合条件的活动。'
        if filter_text:
            message = '\n'.join(filter(None, (filter_text, '没有确认匹配的活动。' if incomplete else message, coverage)))
        return answer((InfoView(f'{region.label} · 活动资料', message, footer=(*notes, HELP)),), 'no_results')
    if mode == 'search' and len(records) == 1:
        record = records[0]
        rows = [InfoRow(f'活动 ID {record.id}', (*period(record), f'资料状态：{state(record, now)}'),
                        kind='schedule',schedule=schedule(record,now,'活动'))]
        description = text_value(record.description)
        if description:
            rows.append(InfoRow('活动说明', (description,)))
        rows.extend(_related_rows(record, catalog))
        rows = (rows[0], *overview_rows(record, rows[1:], gacha_ids=_gacha_ids(catalog),
                                        total_command=_record_total_command(record, repository, now, region.code)))
        view = InfoView(record.title, f'{region.label} · 活动详情', record.image_url or record.detail_image_url,
                        rows, notes, 'activity-summary', presentation='activity',
                        visual_footer=footer(catalog, diagnostics=False), hero_logo_url=record.logo_url,
                        activity_sheet=ActivitySheet((record,), region.label, offset, catalog.cache_state == 'stale'))
        return _activity_answer(view, record, region.code)
    rows = (InfoRow(r.title, (f'活动 ID {r.id}', *period(r), f'资料状态：{state(r, now)}'),
                    r.image_url, f'/查活动 {r.id}',
                    image_kind='wide', kind='banner', schedule=schedule(r, now, '活动'),
                    children=_list_facts(r)
                    + ((InfoRow('命中的加成', matches[r.id], kind='fact'),) if matches.get(r.id) else ())
                    + _related_rows(r, catalog, include_songs=False)) for r in records)
    heading = '历史活动' if mode == 'history' else '活动列表' if mode == 'list' else '活动候选'
    title = f'{region.label} · {heading}'
    count = f'匹配 {len(records)} 期' if filter_text else f'共 {len(records)} 个'
    subtitle = count + (' · 日本时间 UTC+9' if region.code == 'jp' else ' · ' + region.zone_label)
    visual_notes = footer(catalog, diagnostics=False)
    if coverage:
        subtitle += '\n' + coverage
    view = list_view(title, rows, subtitle=subtitle, notes=notes,
                     presentation='activity', visual_footer=visual_notes)
    sheet = ActivitySheet(records, region.label, offset, catalog.cache_state == 'stale')
    return answer((replace(view, activity_sheet=sheet),))


def _gacha_ids(catalog):
    return {str(gacha.id) for gacha in catalog.gachas} if available(catalog, 'gachas') else set()


def _current(server, repository, now):
    source = repository.event_cutoffs
    try:
        with source.foreground():
            deadline = source.deadline()
            event = source.event(server, deadline)
            total_command = _total_command(event)
    except SourceError as exc:
        return InfoAnswer({'not_found': '当前没有可用活动资料。', 'pending': '活动资料尚未就绪，请稍后重试。',
                           'rate_limited': '来源限流，请稍后重试。'}.get(exc.code, '活动资料暂不可用，请稍后重试。'),
                          exc.code if exc.code in {'not_found', 'pending', 'rate_limited'} else 'data_unavailable')
    label = {'ended': '已结束', 'upcoming': '尚未开始', 'finished': '已结束'}.get(event.status, event_status(event))
    if event.stale or label in {'状态未知', '本地历史观测'}:
        label = ''
    status_line = (f'来源状态：{label}',) if label else ()
    rows = [InfoRow(f'{event.title}（活动 ID {event.event_id}）',
                    (*status_line, f'开始：{display_time(event.start_ms, server)}',
                     f'结束：{display_time(event.end_ms, server)}', f'时间按{zone_label(server)}显示。'),
                    kind='schedule',schedule=InfoSchedule(f'活动 ID {event.event_id}',label,
                        display_time(event.start_ms,server),display_time(event.end_ms,server),zone_label(server), stale=event.stale))]
    event_command = ''
    for song in event.songs:
        body = (f'歌曲 ID {song.music_id} · 挑战 ID {song.challenge_id}',)
        if song.enabled and song.collect_status in {'collecting', 'finalizing', 'archived'}:
            event_command = f"/查榜线 {'hk' if server == 'tw' else server} 锁定活动{event.event_id}"
        else:
            body += ('单曲榜未开放或尚未采集。',)
        rows.append(InfoRow(song.title, body, song.jacket, '', '挑战歌曲', kind='song',
                            song_id=int(song.music_id) if song.music_id.isdecimal() else None))
    if event_command:
        rows[0] = replace(rows[0], command=event_command)
    notes = list(event.notes)
    visual_notes = list(event.notes)
    hero = event.banner
    match = None
    if hasattr(repository, 'capture_catalog'):
        catalog = repository.capture_catalog()
        calendar = getattr(catalog, 'activity_calendars', {}).get('jp' if server == 'jp' else 'intl')
        records = catalog.activities if server == 'jp' else calendar.records if calendar else ()
        if records:
            match = next((record for record in records if str(record.id) == event.event_id
                          and record.start_at is not None and record.end_at is not None
                          and round(record.start_at * 1000) == event.start_ms
                          and round(record.end_at * 1000) == event.end_ms), None)
            if match and match.ranking_modes == () and (event_command or total_command):
                match = None
            if match and event.source == 'haneoka' and event.metadata_version not in ('', 'unknown', match.release):
                match = None
            if match and match.event_type_id == TRIAL_EVENT and (event.songs or total_command):
                match = None
            if match:
                if match.notice:
                    start = display_time(round(match.notice.start_at * 1000), server)
                    end = display_time(round(match.notice.end_at * 1000), server)
                    # A corrected announcement window does not supply a live status.
                    rows[0] = replace(rows[0], body=(*status_line, f'开始：{start}', f'结束：{end}',
                                                    f'时间按{zone_label(server)}显示。'),
                                      schedule=replace(rows[0].schedule, start=start, end=end))
                if catalog.cache_state == 'fresh':
                    rows[0] = replace(rows[0], schedule=replace(rows[0].schedule, end_reminder=_end_reminder(match)))
                hero = match.image_url or event.banner
                same_catalog = catalog.metadata.get('catalog_server', 'jp') == REGIONS[server].catalog
                if same_catalog:
                    local_songs={str(song.id):song for song in catalog.songs}
                    for index,song in enumerate(event.songs,1):
                        local=local_songs.get(song.music_id)
                        if local and local.jacket_url:rows[index]=replace(rows[index],image_url=local.jacket_url)
                    rows.extend(_related_rows(match, catalog,
                        challenge_song_ids={song.music_id for song in event.songs}))
                    notes.extend(footer(catalog))
                    visual_notes.extend(footer(catalog,diagnostics=False))
                else:
                    note = '补充资料来源：Haneoka intl（已核对活动身份与时间）'
                    notes.append(note)
                    visual_notes.append(note)
                    if catalog.cache_state == 'stale':
                        note = 'intl 明细暂用旧缓存。'
                        notes.append(note)
                        visual_notes.append(note)
                gacha_ids = _gacha_ids(catalog) if same_catalog else ()
                rows = (rows[0], *overview_rows(match, rows[1:], gacha_ids=gacha_ids, total_command=total_command))
    if not event.songs and (not match or (match.event_type_id != TRIAL_EVENT and not match.challenge_songs)):
        rows = [rows[0], InfoRow('挑战歌曲', ('当前资料没有挑战歌曲榜。',)), *rows[1:]]
    if not match:
        rows.append(InfoRow('补充资料', ('尚未取得与该服本期活动身份及时间一致的详情资料。',)))
        if total_command:
            rows.append(InfoRow('挑战歌曲总榜', command=total_command))
    notes.append('资料来源：' + ('Haneoka Game Records' if event.source == 'haneoka' else event.source))
    visual_notes.append(notes[-1])
    region = REGIONS[server].label
    sheet = ActivitySheet((match,) if match else (), region, SERVERS[server][1],
                          event.stale or bool(match and catalog.cache_state == 'stale'),
                          has_status=bool(label))
    view = InfoView(event.title, subtitle=f'{region} · 实时活动（当前／最近）', hero_url=hero,
                    rows=tuple(rows), footer=tuple(notes), layout='activity-summary', presentation='activity',
                    visual_footer=tuple(visual_notes), activity_sheet=sheet)
    return _activity_answer(view, match, server)


# Calendar resource identity is deliberately separate from the four ranking regions.
CALENDAR_SERVERS = {'jp': 'jp', '日服': 'jp', 'intl': 'intl', 'tw': 'intl',
                    '台服': 'intl', '臺服': 'intl', '国际服': 'intl', '國際服': 'intl',
                    'en': 'intl', '英服': 'intl'}


def _calendar(server, mode, repository, now):
    catalog = repository.capture_catalog()
    calendar = getattr(catalog, 'activity_calendars', {}).get(server)
    if calendar is None:
        # Older JP publications remain usable; never borrow JP dates for intl.
        if server != 'jp' or not available(catalog, 'activities'):
            return unavailable('活动日程')
        records = catalog.activities
    else:
        records = calendar.records
    records = tuple(replace(r, start_at=r.notice.start_at, end_at=r.notice.end_at)
                    if r.notice else r for r in records)
    zone = timezone(timedelta(hours=8))
    def stamp(value):
        return datetime.fromtimestamp(value, zone).strftime('%Y-%m-%d %H:%M:%S') + '（北京时间 UTC+8）'
    valid = [r for r in records if all(type(v) in (int, float) and math.isfinite(v)
             for v in (r.start_at, r.end_at)) and r.start_at < r.end_at]
    active = [r for r in valid if r.start_at <= now < r.end_at]
    ended = sorted((r for r in valid if r.end_at <= now), key=lambda r: r.end_at, reverse=True)
    future = sorted((r for r in valid if r.start_at > now), key=lambda r: r.start_at)
    unknown = len(valid) != len(records)
    recent = ended[0] if ended else None
    upcoming = future[0] if future else None
    lines = []
    evidence_expires_at = None
    time_status = 'unavailable'
    exact_time = None
    calendar_source_url = None
    active_tie = len(active) > 1
    recent_tie = len(ended) > 1 and ended[0].end_at == ended[1].end_at
    next_tie = len(future) > 1 and future[0].start_at == future[1].start_at
    time_withheld = active_tie
    if mode == '下期':
        time_withheld = next_tie or (upcoming is not None and unknown)
        if next_tie:
            lines.append('多期活动同时开始，暂不能唯一确定下期。')
        elif upcoming and not unknown:
            lines.append(f'下一期《{upcoming.title}》将于 {stamp(upcoming.start_at)} 开始。')
            time_status = 'exact'
            exact_time = CalendarTime(upcoming.title, upcoming.start_at, upcoming.id)
        else:
            lines.append('当前已读取的资料还不能确定下一期开启时间。')
    elif active_tie:
        lines.append('资料中存在时间重叠的活动，暂不能唯一确定本期。')
    elif active:
        current = active[0]
        time_status = 'exact'
        exact_time = CalendarTime(current.title, current.start_at if mode == '日程开始' else current.end_at, current.id)
        if mode == '日程开始':
            lines.append(f'《{current.title}》已于 {stamp(current.start_at)} 开始，目前进行中。')
        else:
            lines.append(f'《{current.title}》正在进行，将于 {stamp(current.end_at)} 结束。')
            if catalog.cache_state == 'fresh' and not unknown and (reminder := _end_reminder(current)):
                lines.append(reminder)
    else:
        if recent_tie:
            lines.append('多期活动同时结束，暂不能唯一确定最近一期。')
        elif recent:
            lines.append(f'最近一期《{recent.title}》已于 {stamp(recent.end_at)} 结束。')
            time_status = 'related'
        else:
            lines.append('当前资料中没有能确认正在进行或最近结束的活动。')
        if next_tie:
            lines.append('多期活动同时开始，暂不能唯一确定下期。')
        elif upcoming and not unknown:
            lines.append(f'下一期《{upcoming.title}》将于 {stamp(upcoming.start_at)} 开始，目前还没开始。')
            time_status = 'related'
        else:
            lines.append('当前已读取的资料还不能确定下一期开启时间。')
    if unknown:
        lines.append('部分活动时间缺失，无法确认完整日程。')
    # A missing future catalog entry may already have a published notice. Only
    # the source adapter can supply a verified explicit body time, never a model.
    if not upcoming and (mode == '下期' or not active):
        notices = getattr(repository, 'activity_announcements', None)
        if notices is not None:
            announced, notice_note, notice_withheld = notices.next(server, now)
            if mode == '下期':
                time_withheld |= notice_withheld
            if announced:
                evidence_expires_at = announced.expires_at
                # With unread candidate notices this date is verified for the named event only.
                time_status = 'exact' if mode == '下期' and not notice_note else 'related'
                if time_status == 'exact':
                    exact_time = CalendarTime(announced.title, announced.start_at)
                    calendar_source_url = announced.url
                lines = [line for line in lines if '还不能确定下一期开启时间' not in line]
                lines.append(f'公告预告《{announced.title}》将于 {stamp(announced.start_at)} 开始。')
                lines.append(f'[查看活动公告]({announced.url})')
            if notice_note:
                lines.append(notice_note)
    label = '日服（JP）' if server == 'jp' else '国际服（台服） · intl'
    if catalog.cache_state == 'stale':
        lines.append('当前使用旧缓存，时间可能已有调整。')
    text = '\n'.join((label + ' · 静态活动日程', *lines))
    return InfoAnswer(text, evidence_expires_at=evidence_expires_at,
                      calendar_time_status=time_status, calendar_time=exact_time, calendar_source_url=calendar_source_url,
                      calendar_time_withheld=time_withheld,
                      recent_calendar_end=CalendarTime(recent.title, recent.end_at, recent.id)
                      if mode == '日程' and recent and not recent_tie and not unknown else None)


def execute_activity(query, repository, *, now=None):
    query = query.strip()
    if not query:
        query = '列表'
    tokens = query.lower().split()
    if tokens[-1] in RETIRED_SECTIONS:
        return InfoAnswer(DETAIL_HINT, 'invalid_arguments')
    server = CURRENT_REGION.get().code
    if len(tokens) == 2 and tokens[0] in {'当前', '最近', '日程', '日程开始', '下期'} and (
            tokens[1] in SERVER_ALIASES or tokens[1] in CALENDAR_SERVERS):
        return InfoAnswer('请把区服放在最前面。\n' + HELP, 'invalid_arguments')
    if tokens == ['intl']:
        return InfoAnswer(HELP, 'invalid_arguments')
    if tokens and tokens[-1] in {'日程', '日程开始', '下期'}:
        if len(tokens) == 1 or len(tokens) == 2 and tokens[0] in CALENDAR_SERVERS:
            resource = CALENDAR_SERVERS[tokens[0]] if len(tokens) == 2 else 'jp'
            return _calendar(resource, tokens[-1], repository, time.time() if now is None else now)
        return InfoAnswer(HELP, 'invalid_arguments')
    if tokens and tokens[0] in SERVER_ALIASES:
        server = SERVER_ALIASES[tokens[0]]
        query = query.split(None, 1)[1].strip() if len(tokens) > 1 else ''
    if query and not normalize(query):
        return InfoAnswer(HELP, 'invalid_arguments')
    if not query or query in {'当前', '最近'}:
        return _current(server, repository, time.time() if now is None else now)
    if server != CURRENT_REGION.get().code:
        return InfoAnswer('请通过 /查活动 [区服] 指定本次资料服。', 'invalid_arguments')
    if (server != 'jp' and hasattr(repository, 'capture_catalog')
            and repository.capture_catalog().metadata.get('catalog_server') != 'intl'):
        return unavailable('活动')
    if not hasattr(repository, 'capture_catalog'):
        return InfoAnswer(HELP, 'invalid_arguments')
    return _static(query, repository, time.time() if now is None else now)
