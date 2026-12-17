# L3: Query regions, local time and direct-command arguments.
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta, timezone
import re
import unicodedata


@dataclass(frozen=True)
class Region:
    code: str
    label: str
    tz: timezone

    @property
    def zone_label(self):
        return self.tz.tzname(None)

    @property
    def catalog(self):
        return 'jp' if self.code == 'jp' else 'intl'


REGIONS = {
    'jp': Region('jp', '日服', timezone(timedelta(hours=9), 'UTC+9')),
    'tw': Region('tw', '港澳台服', timezone(timedelta(hours=8), 'UTC+8')),
    'kr': Region('kr', '韩服', timezone(timedelta(hours=9), 'UTC+9')),
    'en': Region('en', '英服', timezone.utc),
}
REGION_ALIASES = {
    'jp': 'jp', '日服': 'jp', 'kr': 'kr', '韩服': 'kr', '韓服': 'kr',
    'en': 'en', '英服': 'en', 'tw': 'tw', 'hk': 'tw', 'intl': 'tw',
    '港服': 'tw', '港澳台服': 'tw', '港澳臺服': 'tw', '国服': 'tw', '國服': 'tw',
    '台服': 'tw', '臺服': 'tw', '国际服': 'tw', '國際服': 'tw',
}
CURRENT_REGION = ContextVar('taki_ranking_default', default=REGIONS['jp'])
RANKING_HEADS = frozenset({'查榜线', '榜线', '查榜線', '榜線', '查激奏舞台', '查激奏榜线', '查竞技场'})
REGION_USAGE = '请用 /主服务器 日服、港澳台服、韩服或英服，或用 /主服务器 重置。'


def catalog_arguments(command: str) -> tuple[Region, str]:
    """Only a leading selector is special. Preserve spelling and quoted titles."""
    args = command.split(None, 1)
    head, rest = args[0], args[1] if len(args) > 1 else ''
    chosen = None
    while rest:
        parts = rest.split(None, 1)
        token = unicodedata.normalize('NFKC', parts[0]).casefold()
        alias = re.sub(r'^(?:server|服务器|伺服器)[=:]', '', token)
        code = REGION_ALIASES.get(alias)
        if not code:
            if alias != token:
                raise ValueError('本次查询可指定日服、港澳台服、韩服或英服。')
            break
        if chosen and chosen != code:
            raise ValueError('请一次指定一个区服。')
        chosen = code
        rest = parts[1] if len(parts) > 1 else ''
    if not chosen:
        return CURRENT_REGION.get(), command
    return REGIONS[chosen], (head + ' ' + rest).rstrip()


def natural_arguments(content: str) -> tuple[Region, str]:
    """A leading server scopes one question. Leave quoted names and embedded mentions alone."""
    parts = content.strip().split(None, 1)
    if len(parts) < 2:
        return CURRENT_REGION.get(), content
    head, question = parts
    # Match the same polite lead-in as the local information parser before
    # selecting a catalog. Never strip it from an unscoped title or question.
    bare = strip_query_prefix(question)
    word = bare.split(None, 1)[0] if bare else ''
    token = unicodedata.normalize('NFKC', word).casefold()
    if token in REGION_ALIASES or re.match(r'^(?:server|服务器|伺服器)[=:]', token):
        return catalog_arguments(head + ' ' + bare)
    for alias in REGION_ALIASES:
        if not token.startswith(alias):
            continue
        tail = bare[len(alias):]
        if tail.startswith(('和', '与', '跟', '、', '或')):
            break
        if alias.isascii() and not re.match(r'[\u3400-\u9fff]', tail):
            continue  # English words such as "ending" are not selectors.
        return catalog_arguments(head + ' ' + alias + ' ' + tail)
    return CURRENT_REGION.get(), content


def strip_query_prefix(question: str) -> str:
    return re.sub(r'^(?:(?:请|請|帮我|幫我|查一下|查询|查詢|查看|看看|想看)\s*)+', '', question)


def preference_argument(command: str) -> str | None:
    parts = unicodedata.normalize('NFKC', command).casefold().split(None, 1)
    if not parts:
        return None
    head = parts[0]
    if head in {'主服务器', '切换服务器', '服务器模式'}:
        return parts[1].strip() if len(parts) > 1 else ''
    if head.endswith('模式') and head[:-2] in REGION_ALIASES:
        return head[:-2] if len(parts) == 1 else command
    return None


def effective_region(personal: str | None, group: str | None, private: bool) -> tuple[Region, str]:
    if personal:
        return REGIONS[personal], '私聊个人主服' if private else '本群个人主服'
    if group and not private:
        return REGIONS[group], '群默认服'
    return REGIONS['jp'], '系统默认服'


# An activity selector can contain a quoted title such as 活动 = "夏日 jp 祭".
_ARGUMENT = re.compile(r'(?:活动ID|活动名称|活动名稱|活动|活動ID|活動名稱|活動|歌名|歌曲ID)\s*=\s*'
                       r'(?:"(?:\\.|[^"\\])*"|[^\s]+)|\S+', re.I)


# Adjacent selectors are valid in a ranking command. Do not break English band
# names or split a title such as 活动="日服 11月" into another region and date.
_RANK_REGION = re.compile(
    r'(?<![a-z])(?:' + '|'.join(sorted(REGION_ALIASES, key=len, reverse=True)) +
    r')(?=$|[^a-z]|t\d|id\d)', re.I)


def ranking_tokens(arguments: str) -> str:
    parts = []
    for token in _ARGUMENT.findall(unicodedata.normalize("NFKC", arguments)):
        if '=' not in token and ':' not in token and '"' not in token:
            token = _RANK_REGION.sub(r' \g<0> ', token)
            token = re.sub(r'(?<=[\u3400-\u9fffA-Za-z!])(?=[tT]\d)|(?<=单档)(?=\d)', ' ', token)
        parts.append(token.strip())
    return ' '.join(parts)


def ranking_arguments(arguments: str, default: str) -> str:
    arguments = ranking_tokens(arguments)
    if arguments == '用法':
        return arguments
    regions, rest = [], []
    for token in _ARGUMENT.findall(arguments):
        alias = re.sub(r'^(?:server|服务器)[=:]', '', token.casefold())
        code = REGION_ALIASES.get(alias)
        if code:
            if code not in regions:
                regions.append(code)
        else:
            rest.append(token)
    return ' '.join((regions or [default]) + rest)
