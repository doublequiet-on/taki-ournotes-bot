# L3: Public chart comparisons and website reference calculations for chat.
# Effects: Reads one identity-checked snapshot and its optional chart rates via the injected repository.
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import permutations

from ..domain.meta_query import ChartReference, DIFFICULTIES, LiveRates, MetaError, MetaSong
from .contracts.info import InfoAnswer
from .entity_lexicon import scoped_song_matches
from .song_analysis_intent import Deck, SongAnalysis


@dataclass(frozen=True)
class AnalysisAnswer(InfoAnswer):
    # Chart identities in display order, without scores or estimates.
    picks: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Chart:
    song: MetaSong
    difficulty: str
    values: dict
    ref: ChartReference
    rates: LiveRates | None

    @property
    def identity(self):
        return self.song.song_id, self.difficulty

    @property
    def label(self):
        return f'《{self.song.title}》{self.difficulty}'

    @property
    def peak(self):
        return self.rates.peak if self.rates else None


def deck_score(rates, deck, seconds):
    """Same 120-order floating-point mean and final floors as Haneoka's ordinary Live table."""
    if not rates or not rates.base or not rates.windows or (deck.great and rates.great_factor is None):
        return None, None
    great = deck.great / 100
    general = 1 - great * (1 - rates.great_factor) if great else 1
    slots = []
    for score, perfect, extra in deck.slots:
        window = rates.windows[(extra + 125) // 250]
        slots.append(tuple(score / 100 * (v * general) + perfect / 100 * (v * (1 - great)) for v in window))
    total = 0.0
    for order in permutations(slots):
        rate = rates.base * general
        for event, row in enumerate(order):
            rate += row[event]
        total += deck.power * rate
    mean = total / 120
    return math.floor(mean), math.floor((mean * 60) / (seconds + deck.overhead)) if seconds else None


def _deck_caption(deck):
    if deck == Deck():
        return '普通按网站默认队伍估算（综合力100万，五人各加分100%，5秒，全P，局间30秒）。'
    if all(not p and not e for s, p, e in deck.slots):
        skills = '加分 ' + '/'.join(str(s) for s, _, _ in deck.slots) + '%，5秒'
    else:
        skills = '加分%:P加分%:延长毫秒 ' + '/'.join(f'{s}:{p}:{e}' for s, p, e in deck.slots)
    return f'普通估算按综合力 {deck.power:,}，{skills}，GREAT {deck.great}%，局间 {deck.overhead} 秒。'


def _percent(value):
    return f'{math.floor(100 * value + .5)}%' if value is not None else '暂无'


def _peak_text(chart):
    if not chart.peak:
        return ''
    ms, count = chart.peak
    return f'约 {ms / 1000:.1f} 秒起的 2 秒最密，有 {count} 个判定点'


def _profile(chart):
    values = chart.values
    facts = []
    if values.get('play_level') is not None:
        facts.append(f"{values['play_level']} 级")
    if values.get('level') is not None and values['level'] != values.get('play_level'):
        facts.append(f"网站等级 {values['level']:g}")
    if values.get('notes') is not None:
        facts.append(f"{values['notes']} 个音符")
    if values.get('nps') is not None:
        facts.append(f"平均每秒 {values['nps']:.2f} 个")
    if chart.song.duration_seconds:
        facts.append(f'时长 {chart.song.duration_seconds:.1f} 秒')
    low, high = values.get('bpm_min'), values.get('bpm_max')
    if low and high:
        facts.append(f'BPM {low:g}' if low == high else f'BPM {low:g}–{high:g}')
    if chart.peak:
        facts.append(_peak_text(chart))
    return '，'.join(facts) or '暂时没有可核实的谱面数据'


def _reference(chart, mode, deck):
    ref = chart.ref
    if mode == 'gekisou':
        values = {'factor': ref.gekisou_score, 'efficiency': ref.gekisou_efficiency}
        # The site's Gekisou view has a relative factor, not an absolute per-deck mean.
        line = f'激奏倍率 {_percent(ref.gekisou_score)}，效率 {_percent(ref.gekisou_efficiency)}'
        if ref.justable is not None:
            line += f'，类型允许 JUST 的判定点 {ref.justable} 个'
        if chart.rates and chart.rates.five_player_ss:
            line += f'，五人房 SS 总分线 {chart.rates.five_player_ss:,}'
    else:
        score, minute = deck_score(chart.rates, deck, chart.song.duration_seconds)
        values = {'score': score, 'minute': minute, 'factor': ref.score, 'efficiency': ref.efficiency}
        line = f'普通倍率 {_percent(ref.score)}，效率 {_percent(ref.efficiency)}'
        if ref.skill_share is not None:
            line += f'，技能覆盖 {_percent(ref.skill_share)}'
        line += f'，平均约 {score:,} 分' if score is not None else '，队伍平均分暂无'
        if score is not None:
            line += f'，每分钟约 {minute:,} 分' if minute is not None else '，每分钟分数暂无'
        if chart.rates and chart.rates.solo_ss:
            line += f'，SS 线 {chart.rates.solo_ss:,}'
    return line, values


def _difficulty(charts, scope, hardest, incomplete):
    candidates = [c for c in charts if c.values.get('notes') and c.values.get('nps') is not None]
    incomplete |= len(candidates) != len(charts)
    if not candidates:
        return f'{scope}的谱面资料不全，暂时没法比较。', True, ()
    direction = -1 if hardest else 1
    def best(field, other):
        return min(candidates, key=lambda c: (direction * c.values[field], direction * c.values[other],
                                              int(c.song.song_id)))
    pick = best('nps', 'notes')
    picks = [pick.identity]
    nps = pick.values['nps']
    prefix = '资料不全，只比较密度和音符数都能核实的谱面。' if incomplete else ''
    if len(candidates) == 1:
        line = f'{scope}只查到{pick.label}，平均每秒 {nps:.2f} 个音符，没法和同级其他谱面比。'
    else:
        density, amount = ('高', '多') if hardest else ('低', '少')
        tie = '并列' if sum(c.values['nps'] == nps for c in candidates) > 1 else ''
        line = (f'{scope}这 {len(candidates)} 张谱里，{pick.label} 平均每秒约 {nps:.2f} 个音符，'
                f'全曲密度{tie}最{density}。')
        other = best('notes', 'nps')
        notes = other.values['notes']
        notes_tie = '并列' if sum(c.values['notes'] == notes for c in candidates) > 1 else ''
        if other.values['notes'] == pick.values['notes']:
            line += f'总音符数也{notes_tie}最{amount}，有 {notes} 个。'
        else:
            line += f'\n只看总音符数，{other.label} {notes_tie}最{amount}，有 {notes} 个。'
            picks.append(other.identity)
        if pick.peak:
            line += f'\n{pick.label} {_peak_text(pick)}。'
        line += '密度只能作参考，实际难度还看局部爆发和手法。'
    return prefix + line, incomplete, tuple(picks)


def _fc(charts, request):
    available = [c for c in charts if c.ref.fc]
    if not available:
        return '没有能核实的实验 FC 定数，暂时没法比较全连负荷。', True, ()
    highest = request.focus == 'fc_high'
    available.sort(key=lambda c: c.ref.fc[0], reverse=highest)
    parts = [f'{c.label} {c.ref.fc[0]:.1f}（可信度{c.ref.fc[1]}）' for c in available[:8]]
    if request.titles:
        parts.extend(c.label + ' 暂无估值' for c in charts if not c.ref.fc)
    line = '网站实验 FC 定数'
    if len(available) > 1:
        line += '（从高到低）' if highest else '（从低到高）'
    if len(available) > 8:
        line += f'，列出前 8 张，共 {len(available)} 张有数据'
    line += '\n' + '\n'.join(parts)
    if len(available) > 1:
        winners = [c for c in available if c.ref.fc[0] == available[0].ref.fc[0]]
        names = '、'.join(f'《{c.song.title}》' for c in winners[:3])
        if len(winners) > 3:
            names += f'等 {len(winners)} 张谱'
        tie = '并列' if len(winners) > 1 else ''
        line = f'按实验估值，{names}的全连负荷{tie}最{"高" if highest else "低"}。\n' + line
    line += '\n这是全连操作负荷估值，不能当成官方等级或全连概率。'
    return line, len(available) != len(charts), tuple(c.identity for c in available[:8])


_SCORE_LABELS = {'factor': '倍率', 'efficiency': '效率', 'minute': '每分钟分数', 'score': '平均分'}


def _rank(charts, request):
    lines, picks = [], []
    missing = False
    for mode in request.modes:
        normal = mode == 'normal'
        if not normal and request.focus == 'minute':
            lines.append('激奏没有可核实的队伍每分钟分数，无法据此排名。')
            missing = True
            continue
        focus = request.focus if normal or request.focus != 'score' else 'factor'
        rows = [(chart, *_reference(chart, mode, request.deck)) for chart in charts]
        valid = [(chart, line, values[focus]) for chart, line, values in rows if values.get(focus) is not None]
        missing |= len(valid) != len(rows)
        name = ('普通' if normal else '激奏') + _SCORE_LABELS[focus]
        if valid:
            best = max(v for _, _, v in valid)
            tied = [(c, line) for c, line, v in valid if v == best]
            picks.extend(c.identity for c, _ in tied[:3])
            titles = '、'.join(c.label for c, _ in tied[:3])
            if len(tied) > 3:
                titles += f'等 {len(tied)} 张谱'
            lines.append(name + ('并列' if len(tied) > 1 else '') + '最高的是' + titles + '。')
            lines.append(tied[0][1] + '。')
        else:
            lines.append(f'{name}暂无可核实的数据。')
    return lines, missing, tuple(dict.fromkeys(picks))


def _compare_scores(charts, label, values, focus):
    a, b = values
    if focus == 'minute' and focus not in a:
        return '激奏没有可核实的队伍每分钟分数。'
    key = focus if focus in a else 'factor'
    if a[key] is None or b[key] is None:
        return ''
    if a[key] == b[key]:
        return label + _SCORE_LABELS[key] + '相同。'
    best = int(b[key] > a[key])
    name = charts[best].song.title
    other = 'efficiency' if key == 'factor' else 'factor' if key == 'efficiency' else ''
    if other and a[other] is not None and b[other] is not None and values[best][other] < values[1-best][other]:
        return (f'{label}看{_SCORE_LABELS[key]}选《{name}》，'
                f'看{_SCORE_LABELS[other]}选《{charts[1-best].song.title}》。')
    return f'{label}{_SCORE_LABELS[key]}更高的是《{name}》。'


def _peer_density(chart, songs):
    """Compare only the same in-game level and difficulty, even for fractional website levels."""
    level, density = chart.values.get('play_level'), chart.values.get('nps')
    if level is None or density is None:
        return ''
    index = DIFFICULTIES.index(chart.difficulty.lower())
    peers = [dict(song.charts[index]) for song in songs]
    known = [p['nps'] for p in peers if p.get('play_level') == level and p.get('nps') is not None]
    if len(known) < 2:
        return ''
    rank = 1 + sum(v < density for v in known)
    tie = '并列' if known.count(density) > 1 else ''
    return f'同为 {chart.difficulty} {level} 级的 {len(known)} 张已知谱面里，平均密度从低到高{tie}排第 {rank}。'


def _describe(charts, request, songs):
    leads, lines, missing = [], [], False
    measures = {mode: [] for mode in request.modes}
    compare = len(charts) == 2
    if compare and request.focus in ('easy', 'hard', 'analysis'):
        lead, missing, _ = _difficulty(charts, '', request.focus == 'hard', False)
        if not missing:
            leads.append(lead.split('\n', 1)[0])
    for chart in charts:
        lines.append(chart.label)
        if request.focus in ('analysis', 'easy', 'hard', 'peak'):
            lines.append(_profile(chart) + '。')
            if not compare:
                peers = _peer_density(chart, songs)
                if peers:
                    lines.append(peers)
                missing |= any(chart.values.get(field) is None for field in ('play_level', 'nps', 'notes'))
            if request.focus == 'peak' and not chart.peak:
                lines.append('判定时间资料不完整，暂时没法定位爆发段。')
                missing = True
        for mode in request.modes:
            line, values = _reference(chart, mode, request.deck)
            measures[mode].append(values)
            lines.append(line + '。')
            missing |= None in values.values()
    if compare and request.focus in _SCORE_LABELS:
        for mode, values in measures.items():
            lead = _compare_scores(charts, '普通' if mode == 'normal' else '激奏', values, request.focus)
            if lead:
                leads.append(lead)
    if request.focus == 'minute' and 'gekisou' in request.modes:
        missing = True
        if not compare:
            leads.append('激奏没有可核实的队伍每分钟分数。')
    return leads + lines, missing


def _select(snapshot, request, rates):
    songs = snapshot.songs
    if request.titles:
        catalog = tuple((s.song_id, s.titles or (s.title,)) for s in songs)
        by_id = {s.song_id: s for s in songs}
        chosen = []
        for name in request.titles:
            ids = scoped_song_matches(name, catalog)
            if not ids:
                raise MetaError('empty', '当前区服的公开曲库里没查到这首歌，请给出歌名或歌曲 ID。')
            if len(ids) > 1:
                options = '、'.join(f'《{by_id[k].title}》{by_id[k].band}（ID {k}）' for k in ids[:4])
                raise MetaError('invalid_argument', f'这个名字对应多个版本，请用歌曲 ID 选一个。{options}')
            if by_id[ids[0]] in chosen:
                raise MetaError('invalid_argument', '这两个名字指向同一首歌，请给出不同的歌曲 ID。')
            chosen.append(by_id[ids[0]])
        songs = chosen
    charts, incomplete = [], False
    difficulty = request.difficulty or ('' if request.level else 'EXPERT')
    field = 'level' if '.' in request.level else 'play_level'
    for song in songs:
        for i, (name, pairs) in enumerate(zip(DIFFICULTIES, song.charts)):
            if difficulty and difficulty != name.upper():
                continue
            values = dict(pairs)
            if 'play_level' not in values:
                continue
            if request.level:
                if values.get(field) is None:
                    incomplete = True
                    continue
                if values[field] != float(request.level):
                    continue
            reference = song.references[i] if song.references else ChartReference()
            charts.append(Chart(song, name.upper(), values, reference, rates.get(f'{song.song_id}:{i}')))
    if request.titles and len(charts) != len(request.titles):
        raise MetaError('partial', f'未查到所选歌曲完整的 {difficulty} 谱面，暂时无法分析。')
    return charts, incomplete


def execute_analysis(request: SongAnalysis, repository):
    footer = ''
    try:
        metrics = repository.song_metrics
        snapshot = metrics.current(request.resource_server)
        source = snapshot.source
        footer = f'\nHaneoka · {source.server} · {source.release_id}'
        fc = request.focus in ('fc', 'fc_high')
        snapshot, rates = metrics.analysis(snapshot, references=fc or 'gekisou' in request.modes,
                                           rates=not (fc or request.efficiency_only))
        charts, incomplete = _select(snapshot, request, rates)
    except MetaError as exc:
        return InfoAnswer(str(exc) + footer, exc.status)
    scope = '日服' if source.server == 'jp' else '国际服'
    level = (request.difficulty + ' ' if request.difficulty else '') + request.level + ' 级'
    if request.level:
        scope += ' ' + level
    elif not request.difficulty:
        scope += ' · 未指定难度，先看 EXPERT'
    elif not request.titles:
        scope += ' · 全曲 ' + request.difficulty
    if request.level and request.focus in ('easy', 'hard'):
        if not charts and not incomplete:
            return InfoAnswer(f'{scope.split()[0]}曲库里没查到 {level}的谱面。' + footer, 'empty')
        line, missing, picks = _difficulty(charts, scope, request.focus == 'hard', incomplete)
        return AnalysisAnswer(line + footer, 'partial' if missing else 'ok', picks=picks)
    if not charts:
        return InfoAnswer(f'{scope}暂时没有可比较的谱面。' + footer, 'partial' if incomplete else 'empty')
    picks = tuple(c.identity for c in charts) if request.titles else ()
    if fc:
        text, missing, picks = _fc(charts, request)
        lines = [text]
    elif not request.titles:
        scope += f' · {len(charts)} 张谱'
        lines, missing, picks = _rank(charts, request)
    elif request.efficiency_only:
        chart = charts[0]
        lines, missing = [chart.label], False
        for mode in request.modes:
            label, value = (('普通', chart.ref.efficiency) if mode == 'normal'
                            else ('激奏', chart.ref.gekisou_efficiency))
            lines.append(f'{label}效率 {_percent(value)}。')
            missing |= value is None
    else:
        lines, missing = _describe(charts, request, snapshot.songs)
    if 'normal' in request.modes:
        if not request.efficiency_only:
            lines.append(_deck_caption(request.deck))
        if request.efficiency_only or request.deck != Deck():
            lines.append('网站倍率和效率仍按固定参考配置（局间 30 秒）。')
    if 'gekisou' in request.modes:
        lines.append('激奏按三段均第 3 名参考，倍率和效率不能换算成你的实得分。')
    if missing or incomplete:
        scope += ' · 资料不全，只列能核实的部分'
    return AnalysisAnswer('\n'.join([scope, *lines]) + footer, 'partial' if missing or incomplete else 'ok',
                          picks=picks)
