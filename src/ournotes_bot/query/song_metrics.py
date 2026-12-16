# L3: Deterministic Meta grammar and selection over a captured source snapshot.
# Effects: Injected repository reads; no model, rendering, platform or direct HTTP.
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from ..domain.regions import CURRENT_REGION
from ..domain.meta_query import (MetaError, MetaFilter, MetaOrder, MetaQuerySpec, MetaResult,
                               MetaRow, MetaCoverage, DIFFICULTIES)
from .contracts.info import InfoAnswer
from .entity_lexicon import band_aliases, band_name_variants
from .song_conditions import DIFFICULTY_NAMES


NOTE = r'(?<![a-z0-9_])note(?![a-z0-9_])'
HIGHEST_LEVEL = r'(?:[难難]度\s*最高|最高\s*[难難]度|等[级級]\s*最高|最[难難])'
HIGHEST_LEVEL_RANKING = (rf'哪一?首.*{HIGHEST_LEVEL}'
                         rf'|{HIGHEST_LEVEL}\s*的?\s*(?:是\s*)?(?:哪一?首|歌|谱面|前\s*(?:\d+|[一二两三四五六七八九十]+)首)')
GAME_PREFIX = (r'^(?:我们\s*(?:的\s*)?)?(?:(?:bang\s+dream\s*!?\s*)?our\s*notes?|on)(?![a-z0-9_])'
               r'\s*(?:里面|里|中)?[\s,:]*')


BANDS = {1: 'MyGO!!!!!', 2: 'Ave Mujica', 3: '梦限大MewType', 4: 'millsage', 5: '一家Dumb Rock!'}


def meta_question_text(question):
    """Identify questions handled by the independent song metrics source."""
    text = unicodedata.normalize('NFKC', question).casefold().strip()
    # Card skill durations are not song timing; preserve their established route.
    if re.search(r'成员卡|角色卡|卡牌|留影卡|支援卡|号卡|技能|(?<![a-z])(?:cards?|snap|support)(?![a-z])', text):
        return None
    if not re.search(rf'最短|最长|{HIGHEST_LEVEL_RANKING}|时长|時間|秒|nps|bpm|密度|{NOTE}.*(?:最多|最少|至少|至多|[<>])|(?:最多|最少).*{NOTE}|按.*(?:等级|音符)|谱面指标', text):
        return None
    return text


def parse_meta_question(question, repository):
    text = meta_question_text(question)
    if text is None:
        return None
    if re.search(r'音频|音源|结算|效率|得分|预测|配队|估计|定数', text):
        raise MetaError('unsupported_field', '这里支持谱面末判定时长、等级、Note 数、NPS 和 BPM；不支持该指标。')
    if re.search(r'台服|港服|韩服|美服|欧服|(?<![a-z])(?:hk|tw|kr|en)(?![a-z])', text):
        raise MetaError('invalid_argument', '歌曲指标按资源区服查询，请指定日服 jp 或国际服 intl。')
    # Scope and address words are accepted only as a question prefix.
    text = re.sub(r'^(?:(?:请问|请|帮我|查一下|查询|找出|找一下|看看|你说|taki(?![a-z0-9_])|立希)[\s,:]*)+', '', text)
    text, game_prefix = re.subn(GAME_PREFIX, '', text)
    text = re.sub(r'^当前\s*(?=日服|国际服|國際服|jp(?![a-z])|intl(?![a-z]))', '', text)
    servers = []
    for pattern, server in ((r'日服|(?<![a-z])jp(?![a-z])', 'jp'), (r'国际服|國際服|(?<![a-z])intl(?![a-z])', 'intl')):
        if re.search(pattern, text):
            servers.append(server)
            text = re.sub(pattern, ' ', text)
    if len(servers) > 1:
        raise MetaError('invalid_argument', '请一次查询一个资源区服。')
    if servers and not game_prefix:
        text = re.sub(GAME_PREFIX, '', text.lstrip())
    text = re.sub(r'^(?:请问|请|帮我|查一下|查询|找出|找一下|看看|\s)+', '', text)
    difficulty = None
    aliases = {'ez':'easy', 'easy':'easy', 'nm':'normal', 'normal':'normal', 'hd':'hard', 'hard':'hard', 'ex':'expert', 'expert':'expert',
               '简单':'easy', '普通':'normal', '困难':'hard', '专家':'expert'}
    diffs = re.findall(r'(?<![a-z])(?:expert|normal|easy|hard|ex|ez|nm|hd)(?![a-z])|简单|普通|困难|专家', text)
    if len(set(aliases[d] for d in diffs)) > 1:
        raise MetaError('invalid_argument', '请一次指定一个难度。')
    if diffs:
        difficulty = aliases[diffs[0]]
        text = re.sub(r'(?<![a-z])(?:expert|normal|easy|hard|ex|ez|nm|hd)(?![a-z])|简单|普通|困难|专家', ' ', text)
    names = {name.casefold(): key for key, name in BANDS.items()}
    names.update({'mygo':1, '夢限大みゅーたいぷ':3, 'mugendai myu-type':3, 'ikka dumb rock!':5})
    for name, target in band_aliases():
        for key, canonical in BANDS.items():
            if band_name_variants(target) & band_name_variants(canonical):
                names[name.casefold()] = key
    bands = []
    # Entity names must be at the start or a token boundary; never infer an unknown band from a title.
    for name in sorted(names, key=len, reverse=True):
        pattern = r'(?<![\w])' + re.escape(name) + r'(?![a-z])'
        match = re.search(pattern, text)
        if match:
            bands.append(names[name])
            text = text[:match.start()] + ' ' + text[match.end():]
    filters, order = [], []
    for match in list(re.finditer(r'(?:歌曲\s*)?id\s*[:=]?\s*([1-9][0-9]{0,15})|(?<!\d)([1-9][0-9]{5})(?!\d)', text)):
        filters.append(MetaFilter('song_id', 'eq', match[1] or match[2]))
    text = re.sub(r'(?:歌曲\s*)?id\s*[:=]?\s*[1-9][0-9]{0,15}|(?<!\d)[1-9][0-9]{5}(?!\d)', ' ', text)
    limits = re.findall(r'前\s*(\d+|[一二两三四五六七八九十]+)\s*(?:首|个|条)?', text)
    text = re.sub(r'前\s*(?:\d+|[一二两三四五六七八九十]+)\s*(?:首|个|条)?', ' ', text)
    def count(value):
        if value.isdigit(): return int(value)
        digits = dict(zip('一二两三四五六七八九', (1,2,2,3,4,5,6,7,8,9)))
        if '十' in value:
            a, b = value.split('十')
            return digits.get(a, 1)*10 + digits.get(b, 0)
        return digits.get(value, 0)
    if len(limits) > 1:
        raise MetaError('invalid_argument', '请只指定一个结果数量。')
    limit = count(limits[0]) if limits else None
    sort_patterns = ((r'最短', 'duration_seconds', 'asc'), (r'最长', 'duration_seconds', 'desc'),
        (HIGHEST_LEVEL, 'level' if difficulty else 'max_level', 'desc'),
        (rf'(?:{NOTE}\s*数?|音符数?)\s*(?:最多|最高)', 'notes', 'desc'),
        (rf'(?:{NOTE}\s*数?|音符数?)\s*(?:最少|最低)', 'notes', 'asc'),
        (r'(?:nps|密度)(?:最高|最大)', 'nps', 'desc'), (r'(?:nps|密度)(?:最低|最小)', 'nps', 'asc'),
        (r'bpm最高|最高bpm', 'bpm_max', 'desc'), (r'bpm最低|最低bpm', 'bpm_min', 'asc'))
    for pattern, field, direction in sort_patterns:
        pattern = '(?:' + pattern + r')(?!\s*(?:>=|<=|=|至少|至多|不低于|不高于|等于))'
        if re.search(pattern, text):
            order.append(MetaOrder(field, direction)); text = re.sub(pattern, ' ', text)
    labels = {
        '谱面时长':'duration_seconds', '时长':'duration_seconds', '等级':'level', 'lv':'level',
        NOTE + r'\s*数':'notes', NOTE:'notes', '音符数':'notes', 'nps':'nps', '密度':'nps',
        '首bpm':'bpm_first', '最低bpm':'bpm_min', '最高bpm':'bpm_max', 'bpm':'bpm_min',
    }
    for label_pattern, field in labels.items():
        pattern = r'按\s*' + label_pattern + r'\s*(升序|降序|从小到大|从大到小)'
        for match in re.finditer(pattern, text):
            order.append(MetaOrder(field, 'asc' if match[1] in ('升序','从小到大') else 'desc'))
        text = re.sub(pattern, ' ', text)
    operator = r'(>=|<=|=|至少|至多|不低于|不高于|等于)'
    for label_pattern, field in labels.items():
        pattern = label_pattern + r'\s*' + operator + r'\s*(\d+(?:\.\d+)?)\s*(?:秒|级)?'
        for match in re.finditer(pattern, text):
            op = {'>=':'gte','至少':'gte','不低于':'gte','<=':'lte','至多':'lte','不高于':'lte','=':'eq','等于':'eq'}[match[1]]
            value = float(match[2]); value = int(value) if value.is_integer() else value
            filters.append(MetaFilter(field, op, value))
        text = re.sub(pattern, ' ', text)
    # Natural suffix comparisons, including "EX 27 级以上" and "120 秒以内".
    pattern = r'(\d+(?:\.\d+)?)\s*(秒|级)\s*(以上|以下|以内)'
    for match in re.finditer(pattern, text):
        filters.append(MetaFilter('duration_seconds' if match[2]=='秒' else 'level',
                                 'gte' if match[3]=='以上' else 'lte', float(match[1])))
    text = re.sub(pattern, ' ', text)
    if difficulty:
        pattern = r'(?<!\d)(\d+(?:\.\d+)?)\s*(以上|以下)'
        for match in re.finditer(pattern, text):
            filters.append(MetaFilter('level','gte' if match[2]=='以上' else 'lte',float(match[1])))
        text = re.sub(pattern, ' ', text)
    if limit is None:
        match = re.search(r'(?<!哪)(\d+|[一二两三四五六七八九十]+)\s*首', text)
        if match:
            limit = count(match[1]);text = text[:match.start()] + ' ' + text[match.end():]
    # A metric-only detail still requires an explicit difficulty for chart metrics.
    mentioned = {field for pattern, field in labels.items() if re.search(pattern, text)}
    if mentioned - {'duration_seconds'} and not difficulty:
        raise MetaError('invalid_argument', '请指定难度：EASY / NORMAL / HARD / EXPERT（EZ / NM / HD / EX）。')
    text = re.sub('|'.join(labels), ' ', text)
    text = re.sub(r'请问|帮我|查一下|查询|找出|显示|告诉我|有哪些|是哪一首|是哪首|哪一?首|哪些|歌曲|谱面指标|谱面|乐队|难度|排序|全部|所有|的|歌|是|多少|和|、|[,，?？。!！\s]', '', text)
    if text:
        raise MetaError('invalid_argument', f'尚不能确认条件“{text[:40]}”。例：家团 EX 27级以上最短的前3首。')
    return MetaQuerySpec(resource_server=servers[0] if servers else CURRENT_REGION.get().catalog, band_ids=tuple(sorted(set(bands))),
        difficulty=difficulty, filters=tuple(filters), order_by=tuple(order), limit=limit if limit is not None else (1 if order else 10))


@dataclass(frozen=True)
class LevelComparison:
    resource_server: str
    difficulty: str
    level: str
    hardest: bool


_WHICH = r'(?:哪一?首歌?|哪一?张谱面?)'
_LEVEL_GROUP = (rf"(?:(?P<difficulty>{'|'.join(DIFFICULTY_NAMES)})(?:难度)?)?"
                r'(?:lv\.?)?(?P<level>[1-9]\d?(?:\.\d)?)(?:级|难度)?')
_JUDGEMENT = r'最(?:简单|容易(?:上手|过)?|好打|水|轻松|适合入门|(?P<hard>困难|难打|难))'
_CHART_TERM = r'(?:歌曲?|谱面)'
_IN_GROUP = rf'的?{_CHART_TERM}?(?:里(?:面)?|中)?,?'
_WHICH_END = rf'(?:的?{_CHART_TERM}?是?{_WHICH}|的谱面?是哪一?张)'
_COMPARISONS = (
    rf'{_WHICH}{_LEVEL_GROUP}(?:的{_CHART_TERM})?{_JUDGEMENT}',
    rf'{_LEVEL_GROUP}{_IN_GROUP}{_WHICH}{_JUDGEMENT}',
    rf'{_LEVEL_GROUP}{_IN_GROUP}{_JUDGEMENT}{_WHICH_END}',
    rf'{_JUDGEMENT}的?{_LEVEL_GROUP}{_WHICH_END}',
)


def _level_comparison(text):
    """Accept a whole comparison only. Extra conditions and other games stay with the chat agent."""
    if '最' not in text or '哪' not in text or re.search(r'\d\s+\d', text):
        return None
    text = re.sub(r'^(?:@?(?:taki|立希))?[\s,:]*(?:请问|请|帮我|你)?'
                  r'(?:评估|分析|觉得|认为|看看|说)?(?:一下|下)?[\s,:]*', '', text)
    game = GAME_PREFIX + r'(?:的\s*)?'
    text, game_prefix = re.subn(game, '', text)
    server = CURRENT_REGION.get().catalog
    region = re.match(r'日服|jp|国际服|國際服|intl', text)
    if region:
        server = 'jp' if region[0] in ('日服', 'jp') else 'intl'
        text = text[region.end():].lstrip(' ,:')
        if not game_prefix:
            text = re.sub(game, '', text)
    text = re.sub(r'\s+', '', text).rstrip('?!。~啊呀呢')
    for pattern in _COMPARISONS:
        match = re.fullmatch(pattern, text, re.I)
        if match and float(match['level']) <= 40:
            difficulty = DIFFICULTY_NAMES[match['difficulty'].upper()] if match['difficulty'] else ''
            return LevelComparison(server, difficulty, match['level'], bool(match['hard']))
    return None


def parse_chat_ranking_question(question):
    """Recognize a complete, single-song ranking in ordinary chat."""
    text = unicodedata.normalize('NFKC', question).casefold().strip()
    comparison = _level_comparison(text)
    if comparison:
        return comparison
    if not re.search(rf'最短|最长|{HIGHEST_LEVEL}', text) or not re.search(r'歌|谱面|时长|哪一?首', text):
        return None
    # A joined address is valid only when the remainder forms a complete band ranking.
    text = re.sub(r'^taki(?=[a-z0-9_])', '', text)
    try:
        spec = parse_meta_question(text, None)
    except MetaError:
        return None
    if (spec is not None and len(spec.band_ids) == 1 and spec.limit == 1
            and len(spec.order_by) == 2 and spec.order_by[0].field in ('duration_seconds', 'level', 'max_level')):
        return spec
    return None


def select_meta(spec, snapshot):
    candidates, missing = [], Counter()
    eligible = complete = unknown = 0
    ranked_fields = {order.field for order in spec.order_by if order.field != 'song_id'}
    required = ranked_fields
    if not ranked_fields.intersection(('level', 'max_level')):
        required = ranked_fields | set(MetaResult(spec, 'ok').fields)
    for song in snapshot.songs:
        values = {'song_id':song.song_id, 'band_ids':song.band_ids, 'duration_seconds':song.duration_seconds,
                  'max_level':song.max_level}
        if spec.difficulty:
            values.update(song.charts[DIFFICULTIES.index(spec.difficulty)])
        pending = set()
        excluded = bool(spec.band_ids and song.band_ids is not None and not set(spec.band_ids).intersection(song.band_ids))
        if spec.band_ids and song.band_ids is None:
            pending.add('band_ids')
        for condition in spec.filters:
            value = values.get(condition.field)
            if value is None:
                pending.add(condition.field);continue
            expected = condition.value
            matches = (bool(set(value).intersection(expected)) if condition.field == 'band_ids' else value in expected) if condition.op == 'in' else (
                value == expected if condition.op == 'eq' else value >= expected if condition.op == 'gte' else value <= expected)
            if not matches:
                excluded = True
        if excluded:
            continue
        if pending:
            unknown += 1;missing.update(pending);continue
        eligible += 1
        absent = {f for f in required if values.get(f) is None}
        if absent:
            unknown += 1;missing.update(absent)
        else:
            complete += 1
        candidates.append(MetaRow(song, tuple(values.items())))
    # Stable multi-key sort, unknown always last independently of direction.
    for order in reversed(spec.order_by):
        known = [r for r in candidates if r.value(order.field) is not None]
        absent = [r for r in candidates if r.value(order.field) is None]
        known.sort(key=lambda r: int(r.value(order.field)) if order.field=='song_id' else r.value(order.field),
                   reverse=order.direction=='desc')
        candidates = known + absent
    # No winner if every candidate lacks the ranked metric.
    ranked = tuple(o.field for o in spec.order_by if o.field!='song_id')
    if ranked and not any(all(r.value(f) is not None for f in ranked) for r in candidates):
        candidates = []
    status = 'partial' if unknown else 'ok' if candidates else 'empty'
    return MetaResult(spec, status, snapshot.source, tuple(candidates[:spec.limit]),
                      MetaCoverage(eligible, complete, unknown, tuple(sorted(missing.items()))),
                      source_missing_fields=tuple(sorted(missing)))


def execute_meta(spec, repository):
    try:
        return select_meta(spec, repository.song_metrics.current(spec.resource_server))
    except MetaError as exc:
        return MetaResult(spec, exc.status, warnings=(str(exc),))


@dataclass(frozen=True)
class _ChartCandidate:
    song_id: int
    title: str
    nps: float
    notes: int


def _compare_charts(request, snapshot):
    field = 'level' if '.' in request.level else 'play_level'
    target = float(request.level)
    candidates = []
    incomplete = False
    for song in snapshot.songs:
        for name, chart in zip(DIFFICULTIES, song.charts):
            difficulty = name.upper()
            if request.difficulty and request.difficulty != difficulty:
                continue
            values = dict(chart)
            if 'play_level' not in values:
                continue  # This difficulty isn't in the song's published chart list.
            if values.get(field) is None:
                incomplete = True
                continue
            if values[field] != target:
                continue
            nps, notes = values.get('nps'), values.get('notes')
            if nps is None or notes is None:
                incomplete = True
                continue
            candidates.append(_ChartCandidate(int(song.song_id), f'《{song.title}》{difficulty}', nps, notes))

    source = snapshot.source
    server = '日服' if source.server == 'jp' else '国际服'
    level = (request.difficulty + ' ' if request.difficulty else '') + request.level + ' 级'
    scope = f'{server} {level}'
    footer = f'\nHaneoka · {source.server} · {source.release_id}'
    if not candidates:
        if incomplete:
            return InfoAnswer(f'{scope}的谱面资料不全，暂时没法比较。' + footer, 'partial')
        return InfoAnswer(f'{server}曲库里没查到 {level}的谱面。' + footer, 'empty')
    # Prefer fewer notes for a density tie on the easy side, more on the hard side.
    # IDs only make the choice of example stable when both measures tie.
    direction = -1 if request.hardest else 1
    pick = min(candidates, key=lambda c: (direction * c.nps, direction * c.notes, c.song_id))
    qualifiers = '资料不全，只比较密度和音符数都能核实的谱面。' if incomplete else ''
    if len(candidates) == 1:
        text = f'{scope}只查到{pick.title}，平均每秒 {pick.nps:.2f} 个音符，没法和同级其他谱面比。'
    else:
        density, amount = ('高', '多') if request.hardest else ('低', '少')
        tie = '并列' if sum(c.nps == pick.nps for c in candidates) > 1 else ''
        text = (f'{scope}这 {len(candidates)} 张谱里，我会选{pick.title}。'
                f'平均每秒约 {pick.nps:.2f} 个音符，密度{tie}最{density}。')
        other = min(candidates, key=lambda c: (direction * c.notes, direction * c.nps, c.song_id))
        notes_tie = '并列' if sum(c.notes == other.notes for c in candidates) > 1 else ''
        if other.notes == pick.notes:
            text += f'总音符数也{notes_tie}最{amount}，有 {pick.notes} 个。'
        else:
            text += f'\n只看总音符数，{other.title} {notes_tie}最{amount}，有 {other.notes} 个。'
        text += '实际打起来还得看局部爆发和手法。'
    return InfoAnswer(qualifiers + text + footer, 'partial' if incomplete else 'ok')


def execute_chat_ranking(request, repository):
    if isinstance(request, LevelComparison):
        try:
            snapshot = repository.song_metrics.current(request.resource_server)
        except MetaError as exc:
            return InfoAnswer(str(exc), exc.status)
        return _compare_charts(request, snapshot)
    result = execute_meta(request, repository)
    return InfoAnswer(result.text(), result.status)


def execute_many(specs, repository):
    if not isinstance(specs, (tuple, list)) or not 1 <= len(specs) <= 4 or any(not isinstance(s, MetaQuerySpec) for s in specs):
        raise MetaError('invalid_argument', '一次逻辑查询支持 1–4 个规范查询。')
    snapshots={}
    for server in dict.fromkeys(spec.resource_server for spec in specs):
        try: snapshots[server]=repository.song_metrics.current(server)
        except MetaError as exc: snapshots[server]=exc
    results=[]
    for spec in specs:
        snapshot=snapshots[spec.resource_server]
        results.append(MetaResult(spec,snapshot.status,warnings=(str(snapshot),)) if isinstance(snapshot,MetaError)
                       else select_meta(spec,snapshot))
    return tuple(results)
