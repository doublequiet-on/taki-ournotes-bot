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


_TITLE = re.compile(r'《([^》]+)》|「([^」]+)」|『([^』]+)』|“([^”]+)”')
_URL = re.compile(r'https?://[^\s<>「」『』》《【】\[\]）)]+')
_ARTICLE_PATH = re.compile(r'/(jp/ja|intl/en)/announcements/([1-9][0-9]{0,15})/?')
_MISSION = re.compile(r'限[时時]任[务務]|期間限定ミッション|limited[ -]time missions?', re.I)
_ENDING = r'(?:截止|到期|[结結]束)'
_WHEN = r'(?:什[么麼][时時]候|啥[时時]候|哪[天日]|[几幾][号號点點]|何[时時])'
_DEADLINE_QUESTION = re.compile(
    r'(?:@?taki(?![a-z0-9_])|立希)?[\s,，、:：]*(?:(?:那|所以|到底|[请請][问問])\s*)*'
    r'(?:(?:日服|[国國][际際]服|[台臺]服|jp|intl)\s*(?:的)?\s*)?'
    r'(?:(?:这|這|那|该|該|本期)?(?:个|個)?(?:限[时時])?任[务務](?:的)?\s*)?'
    rf'(?:{_ENDING}(?:[时時][间間]|日期|期限)?(?:是|在|到)?{_WHEN}?|{_WHEN}(?:才|就|[会會])?{_ENDING}'
    rf'|(?:最多|[还還]能|可以)?(?:做到|开放到|開放到|[来來]得及做到){_WHEN})[呢啊呀吗嗎么麼？?。\s]*', re.I)
_MISSION_HEADING = re.compile(
    r'^[✦◆■●]\s*[^\n]*(?:期間限定ミッション|limited[ -]time missions?)\s*$'
    r'|^[【\[]?(?:期間限定ミッション|limited[ -]time missions?)[】\]]?\s*$', re.I | re.M)
_NEXT_SECTION = re.compile(r'^[✦◆■●]', re.M)
_OFFSET = re.compile(r'\b(?:UTC|GMT)(?:[ \t]*([+-])(\d{1,2})(?::(\d{2}))?)?\b', re.I)
_RANGE = r'\s*(?:~|〜|～|–|—|－|-|\bto\b)\s*'


@dataclass(frozen=True)
class QuotedNoticeDeadline:
    server: str | None
    query: str
    title: str
    mission: bool


def quoted_notice_deadline(question, quoted):
    """Use the quote as an object hint, never as evidence of a date."""
    question = unicodedata.normalize('NFKC', question)
    if not quoted or not _DEADLINE_QUESTION.fullmatch(question):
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
    if server != link_server and title.isdecimal():
        # The site tool interprets a decimal keyword as an article ID.
        query = ''
    return QuotedNoticeDeadline(server, query, title, mission)


def quoted_notice_end(fields, server, *, mission):
    """Accept a single explicitly scoped period; keep publication dates out."""
    text = unicodedata.normalize('NFKC', fields['text'])
    if fields['text_truncated'] or CHANGED.search(fields['title']) or BODY_CHANGED.search(text):
        return None
    immediate_period = False
    if mission:
        headings = list(_MISSION_HEADING.finditer(text))
        if len(headings) != 1:
            return None
        heading = headings[0]
        after = heading.end()
        # An unmarked heading only identifies the next period when they are
        # adjacent. Otherwise plain text cannot establish the section boundary.
        immediate_period = not _NEXT_SECTION.match(heading.group())
        following = _NEXT_SECTION.search(text, after)
        text = text[after:following.start() if following else None].strip()
    elif not (JP_TITLE if server == 'jp' else EN_TITLE).search(fields['title']):
        return None
    if server == 'jp':
        period = '開催期間' if mission else '(?:イベント)?開催期間'
        label = rf'(?:【{period}】|{period})'
    else:
        period = r'(?:(?:Limited[ -]Time )?Mission (?:Period|Duration)|Period)' if mission else r'Event (?:Period|Duration)'
        label = rf'\[?{period}\]?[:：]?'
    matches = list(re.finditer(r'^' + label + r'\s*' + DATE + _RANGE + DATE + r'(?![\d:])', text, re.I | re.M))
    if len(matches) != 1 or immediate_period and matches[0].start() != 0:
        return None
    offset = timedelta(hours=9)
    offsets = set(_OFFSET.findall(text))
    if offsets or server == 'intl':
        if len(offsets) != 1:
            return None
        sign, hour, minute = offsets.pop()
        minutes = int(minute or 0)
        if minutes >= 60:
            return None
        offset = timedelta(minutes=(-1 if sign == '-' else 1) * (int(hour or 0) * 60 + minutes))
        if not timedelta(hours=-12) <= offset <= timedelta(hours=14):
            return None
    values = [int(value or 0) for value in matches[0].groups()]
    try:
        zone = timezone(offset)
        start, end = datetime(*values[:6], tzinfo=zone), datetime(*values[6:], tzinfo=zone)
    except ValueError:
        return None
    return end.astimezone(timezone(timedelta(hours=8))) if start < end else None
