# L3: Complete chat requests and short, actor-local follow-ups for Haneoka song analysis.
# Effects: Read title and alias spellings only. Execution resolves them in the public snapshot.
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace

from ..domain.regions import CURRENT_REGION
from .entity_lexicon import song_alias_spellings
from .song_conditions import DIFFICULTY_NAMES


@dataclass(frozen=True)
class Deck:
    power: int = 1_000_000
    # Score up (%), PERFECT score up (%), extra skill time (ms).
    slots: tuple[tuple[int, int, int], ...] = ((100, 0, 0),) * 5
    great: int = 0
    overhead: int = 30


@dataclass(frozen=True)
class SongAnalysis:
    resource_server: str
    difficulty: str = ''
    level: str = ''
    titles: tuple[str, ...] = ()
    focus: str = 'analysis'
    modes: tuple[str, ...] = ()
    deck: Deck = Deck()
    followup: bool = False
    picks: tuple[tuple[str, str], ...] = ()
    efficiency_only: bool = False


_FC = re.compile(r'全[连連]|定[数數]|(?<![a-z])fc(?![a-z])', re.I)
_NEGATIVE = re.compile(r'不要|不用|(?<![分区])别|不看|不考虑|忽略|不问|不想|不需要|除去|除了|排除|不谈'
                       r'|不算|无需|先不|不查|不含|去掉|不说|不在乎|不管|不论|不提|不关心|不必|不是')
_EXCLUDE_FC = re.compile(r'(?:先)?(?:不要|别|不用|不需要|不必|不|忽略|去掉|排除)(?:看|用|考虑|谈|提|说|算|查|管)?'
                         r'(?:实验)?(?:fc|全[连連])?(?:定[数數]|估值)|(?:不用|不要|别|不)(?:考虑|管|看|提)(?:fc|全[连連])')
_MODE = re.compile(r'普通(?!难度|谱面)|通常|常规|激奏|gekisou')
_DIFF = re.compile(r'expert|easy|hard|normal|exp|ex|hd|nm|ez|专家|困难难度|普通难度|简单难度|普通(?=谱面)')
_SERVER = re.compile(r'日服|国际服|國際服|jp|intl')
_SCORE = re.compile(r'效率|倍率|平均分数?|参考分数?|高分|分数|得分|算分|每分钟|每分得分|打多少分|多少分|分高|分最高|ss线|ss门槛')
_SIGNAL = re.compile(r'分析|评估|难点|爆发|密度|手感|好打|难打|难吗|难不难|谱面怎么样|简单|容易|更难|最难|轻松|哪首水|比较|对比'
                     r'|激奏|普通模式|综合力|总力|战力|技能加分|' + _FC.pattern + '|' + _SCORE.pattern)
_LEVEL = re.compile(r'(?:lv\.?)?([1-9][0-9]?(?:\.[0-9]+)?)(?:级|难度)?')
_SLOT = r'[0-9]{1,3}%?(?::[0-9]{1,3}%?(?::[0-9]{1,4})?)?'
_TEAM = re.compile(
    rf'(?P<slots>技能加分|加分技能|技能|全员加分|全员|五人加分|加分)[:=+]?'
    rf'(?P<values>{_SLOT}(?:[/,、]{_SLOT}){{0,4}})'
    r'|(?:总综合力|综合力|总力|战力|power)[:=]?(?P<power>\d{1,8}(?:\.\d{1,4})?)(?P<wan>万)?'
    r'|great(?:率)?[:=]?(?P<great>\d{1,3})%'
    r'|(?:间隔|局间)[:=]?(?P<overhead>\d{1,3})秒')
_ADDRESS = re.compile(r'^(?:@?(?:taki|立希))?[\s,:]*(?:请问|请|帮我|你能不能|你能|你)?')
# Reject any unconsumed condition, including band restrictions, other games, negation and personal play history.
_WORDS = re.compile(
    r'这两首|这两张|这首|这张|两首|这两个|它们|第一首|第二首|刚才|接着|继续|如果|改成|换成|改用|换到|切到|换|按|以及|以|用|那|再|只看|也|都'
    r'|呢|吧|啊|吗|一下|下|帮我|给我|你觉得|觉得|看看|看|查查|查|算算|算|说说|说|介绍|请|我|评估|分析|比较|对比|比一比|比|评价'
    r'|难点|爆发段?|最密|两秒|2秒|平均|密度|手感|上手|入门|适合|好不好打|好打|难打|难不难|简单|容易|轻松|最难|更难|难度|难|水|通关|过|好'
    r'|哪里|哪儿|谁|哪个|哪一?首|哪一?张|更|最|较|高|低|大|小|强|分别|各|和|与|跟|还是|vs\.?|或者|及|的|是|在|里|中|有|什么|哪些'
    r'|歌曲?|曲子|乐曲|谱面|打|多少|能|拿|跑|怎么样|如何|模式|两种|两边|双模式|参考|网站|默认|配置|队伍|预估|实验|估值|可信度|[?,、。!~:+/&]')


def _clean(text):
    return unicodedata.normalize('NFKC', text).casefold().strip()


def asks_fc(text):
    text = re.sub(r'《[^》]+》', '', _clean(text))
    text = re.sub(r'(?:已经|刚刚?|昨天|曾经|上次)?(?:fc|全[连連])(?:了|过|達成|达成)', '', text)
    return bool(_FC.search(text) and not _NEGATIVE.search(text))


def analysis_topic(text):
    return bool(_SIGNAL.search(_clean(text)))


def tool_analysis(question, server, ids, difficulty, focus):
    """A tool may select verified identities, never invent a team or opt the user into estimates."""
    if not analysis_topic(question) or not 1 <= len(set(ids)) == len(ids) <= 2:
        return None
    if focus == 'fc' and not asks_fc(question):
        return None
    text = re.sub(r'\s+', '', _clean(question))
    team = _deck(text, Deck())
    if not team or re.search(r'综合力|战力|总力|great\d|技能加分', team[0]):
        return None
    modes = {'normal': ('normal',), 'gekisou': ('gekisou',), 'both': ('normal', 'gekisou')}.get(focus, ())
    if modes:
        focus = 'efficiency' if '效率' in text else 'score'
    return SongAnalysis(server or CURRENT_REGION.get().catalog, difficulty, titles=tuple(map(str, ids)),
                        focus=focus, modes=modes, deck=team[1])


def _titles(text, repository):
    names = []
    singles = set()
    if repository is not None:
        for song in repository.songs:
            spellings = (song.title, *song.titles, *song.localized.get('title', {}).values())
            names.extend(spellings)
            singles.update(_clean(n) for n in spellings if isinstance(n, str) and len(_clean(n)) == 1
                           and not n.isascii())
        names.extend(song_alias_spellings())
    # Reserve the entire title before parsing difficulty and mode words inside it.
    literals = {_clean(name) for name in names if isinstance(name, str) and len(name.strip()) >= 2}
    alternatives = [re.escape(n) for n in sorted(literals, key=len, reverse=True) if n in text]
    pattern = r'《([^《》\n]{1,160})》|(?:歌曲?\s*)?id\s*[:=]?\s*([1-9]\d{0,15})|(?<!\d)(1\d{5})(?!\d|万)'
    if alternatives:
        pattern += '|' + '|'.join(alternatives)
    # A one-character title like 唱 is also a common verb. Only take a standalone
    # name or a name immediately qualified by a difficulty, never part of 唱歌.
    if singles:
        token = '[' + re.escape(''.join(sorted(singles))) + ']'
        pattern += rf'|(?<!\S){token}(?!\S)|{token}(?=\s*(?:expert|hard|normal|easy|ex|hd|nm|ez)(?![a-z]))'
    titles = []
    def extract(m):
        if m[3] and re.search(r'(?:综合力|战力|总力|power)\s*[:=]?\s*$', text[:m.start()]):
            return m[0]
        titles.append((m[1] or m[2] or m[3] or m[0]).strip())
        return ' '
    return re.sub(pattern, extract, text), tuple(titles)


def _deck(text, previous):
    changes = {}
    for match in _TEAM.finditer(text):
        if match['slots']:
            key = 'slots'
            parts = re.split(r'[/,、]', match['values'].replace('%', ''))
            if len(parts) not in (1, 5):
                return None
            slots = []
            for part in parts:
                score, perfect, extension = (list(map(int, part.split(':'))) + [0, 0])[:3]
                if extension > 6000:
                    return None
                slots.append((score, perfect, extension))
            value = tuple(slots) * (5 if len(slots) == 1 else 1)
        elif match['power']:
            key = 'power'
            if '.' in match['power'] and not match['wan']:
                return None
            value = round(float(match['power']) * (10000 if match['wan'] else 1))
            if not 1 <= value <= 99_999_999:
                return None
        else:
            key = 'great' if match['great'] else 'overhead'
            value = int(match[key])
            if value > (100 if key == 'great' else 600):
                return None
        if key in changes:
            return None
        changes[key] = value
    return _TEAM.sub('', text), replace(previous, **changes), bool(changes)


def _focus(text, previous, modes, team):
    if asks_fc(text):
        if re.search(r'最低|简单|容易|好打|入门|更低', text):
            return 'fc'
        # A change of metric keeps the direction of the comparison. The
        # explicit FC request above is still mandatory in this very turn.
        return 'fc_high' if (re.search(r'最高|最难|更高|更难', text)
                             or previous and previous.focus in ('hard', 'fc_high')) else 'fc'
    if '每分钟' in text or '每分得分' in text:
        return 'minute'
    if '效率' in text:
        return 'efficiency'
    if '倍率' in text:
        return 'factor'
    if _SCORE.search(text) or team:
        return 'score'
    if re.search(r'爆发|最密|难点|难在哪|最难在哪', text):
        return 'peak'
    if re.search(r'最难|更难|难打|难吗|难不难|密度(?:最|更)(?:高|大)', text):
        return 'hard'
    if re.search(r'好打|简单|容易|更水|轻松|入门|通关|密度', text):
        return 'easy'
    if previous and previous.focus not in ('fc', 'fc_high') and not re.search(r'分析|评估', text):
        if not modes or previous.focus in ('score', 'minute', 'factor', 'efficiency'):
            return previous.focus
    return 'score' if modes else 'analysis'


def parse_analysis(question, repository=None, previous=None):
    """Never guess an entity from a fragment of a compound or out-of-scope question."""
    raw = _clean(question)
    if not previous and not _SIGNAL.search(raw):
        return None
    raw = _EXCLUDE_FC.sub('', raw)
    if len(raw) > 420 or _NEGATIVE.search(raw) or re.search(r'\d\s+\d', raw):
        return None
    raw = _ADDRESS.sub('', raw, count=1).strip()
    raw = re.sub(r'^(?:(?:bang\s+dream\s*!?\s*)?our\s*notes?|on)(?![a-z])\s*的?', '', raw)
    # Bind the numeric value to its power label before recognising six-digit song IDs.
    raw = re.sub(r'(\d{1,8}(?:\.\d{1,4})?万?)\s*(综合力|战力|总力)', r'\2\1', raw)
    raw, titles = _titles(raw, repository)
    if len(titles) > 2 or any(not title for title in titles) or len(set(titles)) < len(titles):
        return None
    text = re.sub(r'\s+', '', raw)
    servers = _SERVER.findall(text)
    if len(servers) > 1:
        return None
    text = _SERVER.sub('', text)
    modes = tuple(dict.fromkeys('gekisou' if term in ('激奏', 'gekisou') else 'normal'
                                for term in _MODE.findall(text)))
    if re.search('两种模式|双模式|两边', text):
        modes = ('normal', 'gekisou')
    text = _MODE.sub('', text)
    diffs = {DIFFICULTY_NAMES[d.removesuffix('难度').upper()] for d in _DIFF.findall(text)}
    if len(diffs) > 1:
        return None
    text = _DIFF.sub('', text)
    values = _deck(text, previous.deck if previous and not titles and '默认' not in text else Deck())
    if values is None:
        return None
    text, deck, team = values
    level = ''
    changed_level = False
    if not titles:
        levels = _LEVEL.findall(text)
        if levels:
            changed_level = bool(previous and re.match(r'^(?:那|换成|改成|换到)', text))
            if len(levels) != 1 or float(levels[0]) > 40 or not (changed_level or re.search(r'哪|最', text)):
                return None
            level = levels[0]
            text = _LEVEL.sub('', text)
    all_songs = bool(not (titles or level) and _SCORE.search(text) and re.search(r'哪一?首|哪一?张', text)
                     and '最' in text and (not previous or re.search(r'全部|全曲|所有', text)))
    if all_songs:
        text = re.sub('全部|全曲|所有', '', text)
    follow = changed_level or not (titles or level or all_songs)
    if follow:
        selection = re.search(r'这两首|两首|这两张|这两个|它们|第一首|第二首|这首|这张', text)
        if not previous or not (selection or changed_level or servers or modes or diffs or team or _SIGNAL.search(text)):
            return None
        titles, level = (() if changed_level else previous.titles), level or previous.level
        if selection:
            chosen = previous.picks
            if selection[0] in ('第一首', '第二首'):
                index = int(selection[0] == '第二首')
                chosen = chosen[index:index + 1]
            count = 1 if selection[0] in ('第一首', '第二首', '这首', '这张') else 2
            if len(chosen) != count or changed_level:
                return None
            if not diffs:
                diffs = {name for _, name in chosen}
                if len(diffs) != 1:
                    return None
            titles, level = tuple(key for key, _ in chosen), ''
    else:
        previous = None
        if not (_SIGNAL.search(text) or _SCORE.search(text) or modes or team):
            return None
    if _WORDS.sub('', _SCORE.sub('', _FC.sub('', text))):
        return None
    if level and not follow and (not re.search('哪一?首|哪一?张', text) or re.search(r'(?<!哪)(?<!一)首', text)):
        return None
    server = previous.resource_server if previous else CURRENT_REGION.get().catalog
    if servers:
        server = 'jp' if servers[0] in ('jp', '日服') else 'intl'
    difficulty = next(iter(diffs), previous.difficulty if previous else '')
    focus = _focus(text, previous, modes, team)
    if not titles and focus == 'analysis' and level:
        focus = 'easy'
    if not titles and (focus in ('peak', 'analysis') or not level and focus in ('hard', 'easy')):
        return None
    if not titles and re.search(r'最低|最小', text) and focus not in ('fc', 'fc_high', 'easy'):
        return None
    if focus in ('score', 'minute', 'factor', 'efficiency'):
        modes = modes or (previous.modes if previous else ()) or ('normal',)
    elif focus == 'analysis' and len(titles) == 1:
        modes = ('normal', 'gekisou')
    elif modes:
        return None  # Do not silently drop a mode constraint on a difficulty question.
    # After a score read, answer a narrow efficiency follow-up without
    # repeating the entire score sheet. Preserve compound and team requests.
    efficiency_only = (follow and len(titles) == 1 and focus == 'efficiency'
                       and bool(previous.modes) and '效率' in text and not team
                       and not _SIGNAL.search(text.replace('效率', '')))
    return SongAnalysis(server, difficulty, level, titles, focus, modes, deck, follow,
                        efficiency_only=efficiency_only)
