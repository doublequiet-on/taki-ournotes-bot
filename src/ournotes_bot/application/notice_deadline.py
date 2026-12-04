# L3: Resolve a quoted game deadline to a notice target and read the matching body section.
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from ..data import normalize
from ..domain.model_calls import ModelError
from ..natural_query.native_tools import chat_query_question, requested_server
from ..sources.haneoka.activity_announcements import BODY_CHANGED, CHANGED, DATE, EN_TITLE, JP_TITLE


_TITLE = re.compile(r'《([^》]+)》|「([^」]+)」|『([^』]+)』|“([^”]+)”|"([^"\n]+)"')
_URL = re.compile(r'https?://[^\s<>「」『』》《【】\[\]）)]+')
_ARTICLE_PATH = re.compile(r'/(jp/ja|intl/en)/announcements/([1-9][0-9]{0,15})/?')
_MISSION = re.compile(r'限[时時]任[务務]|期間限定ミッション|limited[ -]time missions?', re.I)
_ENDING = r'(?:截止|到期|[结結]束)'
_WHEN = r'(?:什[么麼][时時]候|啥[时時]候|哪[天日]|[几幾][号號点點]|何[时時])'
_DEADLINE_QUESTION = re.compile(
    r'(?:@?taki(?![a-z0-9_])|立希)?[\s,，、:：]*(?:(?:那|所以|到底|[请請][问問])\s*)*'
    r'(?:(?:日服|[国國][际際]服|[台臺]服|jp|intl)\s*(?:的)?\s*)?'
    r'(?:(?:这|這|那|该|該|本期)?(?:个|個)?(?:限[时時])?(?:任[务務]|活[动動])(?:的)?\s*)?'
    rf'(?:{_ENDING}(?:[时時][间間]|日期|期限)?(?:是|在|到)?{_WHEN}?|{_WHEN}(?:才|就|[会會])?{_ENDING}'
    rf'|(?:最多|[还還]能|可以)?(?:做到|开放到|開放到|[来來]得及做到){_WHEN})[呢啊呀吗嗎么麼？?。\s]*', re.I)
_MISSION_HEADING = re.compile(
    r'^[ \t]*(?:[✦◆■●][ \t]*)?[【\[]?(?P<prefix>[^\n]*?)(?:期間限定ミッション|limited[ -]time missions?)[】\]]?[ \t]*$',
    re.I | re.M)
_GENERIC_MISSION_PREFIX = re.compile(r'(?:特別(?:カバー)?楽曲追加記念)?', re.I)
_NEXT_SECTION = re.compile(r'\n\n|^[✦◆■●]|^[【\[]?(?:ログインボーナス|login bonus)[】\]]?[ \t]*$', re.I | re.M)
_OFFSET = re.compile(r'(?:UTC|GMT)(?:[ \t]*([+-])(\d{1,2})(?::(\d{2}))?)?', re.I)
_RANGE = r'\s*(?:~|〜|～|–|—|－|-|\bto\b)\s*'


@dataclass(frozen=True)
class QuotedNoticeDeadline:
    server: str | None
    query: str
    title: str
    mission: bool


def implicit_notice_question(question):
    question = unicodedata.normalize('NFKC', question)
    return bool(_DEADLINE_QUESTION.fullmatch(question) and re.search(
        r'(?:[这這那](?:个|個)?|[该該])(?:限[时時])?(?:任[务務]|活[动動])', question))


def quoted_notice_deadline(question, quoted):
    """Use the quote as an object hint, never as evidence of a date."""
    question = unicodedata.normalize('NFKC', question)
    if not _DEADLINE_QUESTION.fullmatch(question):
        return None
    quoted = unicodedata.normalize('NFKC', quoted)
    mission = bool(_MISSION.search(quoted) or (
        re.search(r'限[时時]', quoted) and re.search(r'任[务務]', quoted)))
    links = set()
    for url in _URL.findall(quoted):
        try:
            parts = urlsplit(url.rstrip('。，、,；;'))
        except ValueError:
            continue
        if parts.scheme == 'https' and parts.netloc in ('haneoka.org', 'haneoka.com'):
            if match := _ARTICLE_PATH.fullmatch(parts.path):
                links.add(match.groups())
    if not mission and not links:
        if implicit_notice_question(question):
            return QuotedNoticeDeadline('jp', '', '', False)
        return None
    titles = {}
    for match in _TITLE.finditer(quoted):
        value = next(part.strip() for part in match.groups() if part is not None)
        if normalize(value) and len(value) <= 80 and not re.search(r'[\r\n]', value):
            titles.setdefault(normalize(value), value)
    title = next(iter(titles.values())) if len(titles) == 1 else ''
    try:
        server = requested_server(chat_query_question(question)) or requested_server(
            chat_query_question(_TITLE.sub('', _URL.sub('', quoted))))
    except ModelError as exc:
        if str(exc) != 'knowledge_server_unsupported':
            raise
        return QuotedNoticeDeadline(None, '', title, mission)
    link_server = link_id = ''
    if len(links) == 1:
        language, link_id = next(iter(links))
        link_server = language.split('/')[0]
    server = server or link_server or 'jp'
    if server == 'common':
        return QuotedNoticeDeadline(None, '', title, mission)
    query = link_id if server == link_server else title
    if len(titles) > 1 or len(links) > 1:
        query = ''
    if server != link_server and title.isdecimal():
        # The site tool interprets a decimal keyword as an article ID.
        query = ''
    return QuotedNoticeDeadline(server, query, title, mission)


def _names(text):
    return {normalize(next(part for part in match.groups() if part is not None)) for match in _TITLE.finditer(text)}


def _mission_section(text, article_title, title):
    article_names = _names(article_title)
    wanted = normalize(title)
    if wanted and article_names and wanted not in article_names:
        return None
    if wanted and not article_names:
        # A short keyword that merely matched a longer name in the index is
        # insufficient to identify a mission in an unquoted article title.
        title_words = unicodedata.normalize('NFKC', article_title).casefold()
        if not re.search(r'(?<![a-z0-9])' + re.escape(title.casefold()) + r'(?![a-z0-9])', title_words):
            return None
    sections = []
    for heading in _MISSION_HEADING.finditer(text):
        prefix = heading['prefix'].strip()
        if not (_GENERIC_MISSION_PREFIX.fullmatch(prefix) and len(article_names) <= 1):
            if not wanted or _names(prefix) != {wanted}:
                continue
        remainder = text[heading.end():]
        following = _NEXT_SECTION.search(remainder)
        section = remainder[:following.start()] if following else remainder
        # Flattened plain text without a structural boundary can only establish
        # a period directly adjacent to the heading.
        structured = text[:heading.start()].endswith('\n\n') or (
            heading.start() == 0 and '\n\n' in remainder)
        sections.append((section.strip(), not structured))
    return sections[0] if len(sections) == 1 else None


def quoted_notice_end(fields, server, *, mission, title=''):
    """Only a period bound to the target and its own clock can supply an end."""
    text = unicodedata.normalize('NFKC', fields['text'])
    if fields['text_truncated'] or CHANGED.search(fields['title']) or BODY_CHANGED.search(text):
        return None
    immediate = False
    if mission:
        section = _mission_section(text, unicodedata.normalize('NFKC', fields['title']), title)
        if section is None:
            return None
        text, immediate = section
    else:
        event = (JP_TITLE if server == 'jp' else EN_TITLE).search(fields['title'])
        if not event or (title and normalize(event[1]) != normalize(title)):
            return None
    if server == 'jp':
        period = '開催期間' if mission else '(?:イベント)?開催期間'
        label = rf'(?:【{period}】|{period})'
    else:
        period = r'(?:(?:Limited[ -]Time )?Mission (?:Period|Duration)|Period)' if mission else r'Event (?:Period|Duration)'
        label = rf'\[?{period}\]?[:：]?'
    periods = list(re.finditer(r'^' + label + r'\s*' + DATE + _RANGE + DATE + r'(?P<zone>[^\n]*)$', text, re.I | re.M))
    if len(periods) != 1 or (immediate and periods[0].start() != 0):
        return None
    period = periods[0]
    suffix = period['zone'].strip()
    offset = timedelta(hours=9)
    next_line = text[period.end():].splitlines()[1:2]
    if next_line:
        adjacent_zone = next_line[0].strip()
        if re.fullmatch(r'\(?(?:UTC|GMT)[^a-zA-Z]*\)?', adjacent_zone, re.I):
            if suffix and suffix != adjacent_zone:
                return None
            suffix = adjacent_zone
    if suffix or server == 'intl':
        if suffix.startswith('(') and suffix.endswith(')'):
            suffix = suffix[1:-1].strip()
        zone_match = _OFFSET.fullmatch(suffix)
        if not zone_match:
            return None
        sign, hour, minute = zone_match.groups()
        minutes = int(minute or 0)
        if minutes >= 60:
            return None
        offset = timedelta(minutes=(-1 if sign == '-' else 1) * (int(hour or 0) * 60 + minutes))
        if not timedelta(hours=-12) <= offset <= timedelta(hours=14):
            return None
    values = [int(value or 0) for value in period.groups()[:-1]]
    try:
        zone = timezone(offset)
        start, end = datetime(*values[:6], tzinfo=zone), datetime(*values[6:], tzinfo=zone)
        return end.astimezone(timezone(timedelta(hours=8))) if start < end else None
    except (ValueError, OverflowError):
        return None
