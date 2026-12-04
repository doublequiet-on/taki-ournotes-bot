# L3: Resolve deadline follow-ups against the requested notice and its own period.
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
_DISCLAIMED_MISSION = re.compile(
    r'(?:不是|并非|並非|不是在[说說問问]|不[问問是做]|[別别]管)\s*(?:[这這那]个?)?(?:限[时時])?任[务務]'
    r'|任[务務](?:先)?(?:放一[边邊]|[暂暫]且不[谈談]|先不[谈談說说])')
_CALL = r'(?:@?taki(?![a-z0-9_])|立希)?[\s,，、:：]*'
_SERVER = r'(?:日服|[国國][际際]服|[台臺]服|jp|intl)'
_WHEN = r'(?:什[么麼][时時]候|啥[时時]候|哪一?[天日]|[几幾][号號日点點]|何[时時])'
_END = r'(?:截止|截至|到期|[结結]束)'
_PARTICLES = r'(?:(?:[来來][着著])|[呢啊呀吗嗎么麼了的？?。！!\s])*'
_DEADLINE = re.compile(
    _CALL + r'(?:(?:那|所以|到底|[请請][问問])\s*)*' + rf'(?:{_SERVER}\s*(?:的)?\s*)?'
    r'(?:(?:[这這那该該]|本期)?[个個]?(?:限[时時])?(?:任[务務]|活[动動])的?\s*)?'
    rf'(?:{_END}(?:[时時][间間]|日期|期限)?(?:是|在|到)?(?:{_WHEN})?|{_WHEN}(?:才|就|[会會])?{_END}'
    rf'|(?:最多|[还還]能|可以)?(?:到|做到|[开開]放到|[来來]得及做到){_WHEN})' + _PARTICLES, re.I)
_REGION_ONLY = re.compile(_CALL + rf'(?:那|[换換](?:成|到)?)?{_SERVER}的?' + _PARTICLES, re.I)
_DEICTIC = re.compile(r'(?:[这這那][个個]?|[该該])(?:限[时時])?(?:任[务務]|活[动動])')
_VERIFIED_REPLY = re.compile(r'^(?:日服|国际服)《.+》(?:限时任务|活动)在北京时间 [^\n]+ 截止')
_MISSION_HEADING = re.compile(
    r'^[ \t]*(?:[✦◆■●][ \t]*)?[【\[]?(?P<prefix>[^\n]*?)(?:期間限定ミッション|limited[ -]time missions?)[】\]]?[ \t]*$',
    re.I | re.M)
_GENERIC_MISSION_PREFIX = re.compile(r'(?:特別(?:カバー)?楽曲追加記念)?')
_NEXT_SECTION = re.compile(r'\n\n|^[✦◆■●]|^[【\[]?(?:ログインボーナス|login bonus)[】\]]?[ \t]*$', re.I | re.M)
_OFFSET = re.compile(r'(?:UTC|GMT)(?:[ \t]*([+-])(\d{1,2})(?::(\d{2}))?)?', re.I)
_RANGE = r'\s*(?:~|〜|～|–|—|－|-|\bto\b)\s*'
_MONTHS = 'January February March April May June July August September October November December'.split()
_EN_DATE = r'(' + '|'.join(_MONTHS) + r')\s+(\d{1,2}),\s*(\d{4}),?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?'
_EVENT_SUFFIX = re.compile(r'["“]([^"”]+)["”]\s+Event\b', re.I)


@dataclass(frozen=True)
class QuotedNoticeDeadline:
    server: str | None
    query: str
    title: str
    mission: bool


def deadline_followup(question):
    question = unicodedata.normalize('NFKC', question)
    return bool(_DEADLINE.fullmatch(question) or _REGION_ONLY.fullmatch(question))


def _titles(text):
    titles = {}
    for match in _TITLE.finditer(text):
        value = next(part.strip() for part in match.groups() if part is not None)
        if normalize(value) and len(value) <= 80 and '\n' not in value and '\r' not in value:
            titles.setdefault(normalize(value), value)
    return titles


def quoted_notice_deadline(question, quoted):
    """The quote identifies what to look up. Only the fetched article supplies dates."""
    question = unicodedata.normalize('NFKC', question)
    quoted = unicodedata.normalize('NFKC', quoted)
    if _REGION_ONLY.fullmatch(question):
        if not _VERIFIED_REPLY.match(quoted):
            return None
    elif not _DEADLINE.fullmatch(question):
        return None
    if _DISCLAIMED_MISSION.search(quoted):
        return QuotedNoticeDeadline('jp', '', '', False)
    mentions_task = bool(_MISSION.search(quoted) or (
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
    if not mentions_task and not links:
        if _DEICTIC.search(question):
            return QuotedNoticeDeadline('jp', '', '', False)
        return None
    mission = mentions_task or bool(re.search(r'任[务務]', question))
    titles = _titles(quoted)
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
    if len(titles) > 1 or len(links) > 1 or (server != link_server and title.isdecimal()):
        query = ''
    return QuotedNoticeDeadline(server, query, title, mission)


def continued_notice_deadline(question, previous_question, answer):
    """Only carry a named notice from the same participant's acknowledged exchange."""
    if _VERIFIED_REPLY.match(answer):
        return quoted_notice_deadline(question, answer)
    if _REGION_ONLY.fullmatch(unicodedata.normalize('NFKC', question)):
        return None
    # The preceding question identifies the subject even if Taki just acknowledged it.
    target = quoted_notice_deadline(question, previous_question)
    if target and target.query:
        return target
    if re.search(r'提[醒示].*(?:任[务務]|活[动動])', previous_question) and not _DISCLAIMED_MISSION.search(answer):
        return quoted_notice_deadline(question, answer)
    return None


def _other_mission(section, wanted):
    for name in _TITLE.finditer(section):
        before = section[:name.start()].rstrip()
        after = section[name.end():].lstrip()
        if (re.match(r"(?:の|的|'s)?\s*(?:専用|專屬|专属|限定|期間限定|限时|限時|exclusive)?\s*(?:ミッション|任[务務]|missions?\b)", after, re.I)
                or re.search(r'missions? (?:for|of)\s*$', before, re.I)):
            subject = normalize(next(part for part in name.groups() if part is not None))
            if not wanted or subject != wanted:
                return True
    return False


def _mission_section(text, article_title, title):
    article_names = _titles(article_title)
    wanted = normalize(title)
    if wanted and article_names and wanted not in article_names:
        return None
    if wanted and not article_names:
        if not re.search(r'(?<![a-z0-9])' + re.escape(title.casefold()) + r'(?![a-z0-9])', article_title.casefold()):
            return None
    sections = []
    for heading in _MISSION_HEADING.finditer(text):
        prefix = heading['prefix'].strip()
        if not (_GENERIC_MISSION_PREFIX.fullmatch(prefix) and len(article_names) <= 1):
            if not wanted or set(_titles(prefix)) != {wanted}:
                continue
        remainder = text[heading.end():]
        following = _NEXT_SECTION.search(remainder)
        section = remainder[:following.start()] if following else remainder
        if _other_mission(section, wanted):
            continue
        structured = text[:heading.start()].endswith('\n\n') or (heading.start() == 0 and '\n\n' in remainder)
        sections.append((section.strip(), not structured))
    return sections[0] if len(sections) == 1 else None


def _event_period(text, article_title, server, wanted):
    event = JP_TITLE.search(article_title) if server == 'jp' else (EN_TITLE.search(article_title) or _EVENT_SUFFIX.search(article_title))
    if not event or (wanted and normalize(event[1]) != normalize(wanted)):
        return None
    heading = r'(?:イベント)?開催期間' if server == 'jp' else r'Event (?:Period|Duration)'
    label = re.compile(r'(?:[✦◆■●][ \t]*)?[【\[]?' + heading + r'[】\]]?:?', re.I)
    periods = []
    for section in text.split('\n\n'):
        first, sep, rest = section.partition('\n')
        if sep and label.fullmatch(first):
            periods.append(rest)
    return periods[0] if len(periods) == 1 else None


def _period_end(text, server):
    for date, english in ((DATE, False), (_EN_DATE, True)):
        match = re.match(date + _RANGE + date + r'(?P<zone>[^\n]*)$', text, re.I | re.M)
        if match:
            break
    else:
        return None
    suffix = match['zone'].strip()
    next_line = text[match.end():].splitlines()[1:2]
    if next_line and re.fullmatch(r'\(?(?:UTC|GMT)[^a-zA-Z]*\)?', next_line[0].strip(), re.I):
        adjacent = next_line[0].strip()
        if suffix and suffix != adjacent:
            return None
        suffix = adjacent
    offset = timedelta(hours=9)
    if suffix or server == 'intl':
        if suffix.startswith('(') and suffix.endswith(')'):
            suffix = suffix[1:-1].strip()
        zone = _OFFSET.fullmatch(suffix)
        if not zone:
            return None
        sign, hour, minute = zone.groups()
        minutes = int(minute or 0)
        offset = timedelta(minutes=(-1 if sign == '-' else 1) * (int(hour or 0) * 60 + minutes))
        if minutes >= 60 or not timedelta(hours=-12) <= offset <= timedelta(hours=14):
            return None
    dates = []
    try:
        for fields in (match.groups()[:6], match.groups()[6:12]):
            if english:
                month, day, year, *clock = fields
                fields = (year, _MONTHS.index(month.title()) + 1, day, *clock)
            dates.append(datetime(*(int(x or 0) for x in fields), tzinfo=timezone(offset)))
        return dates[1].astimezone(timezone(timedelta(hours=8))) if dates[0] < dates[1] else None
    except (ValueError, OverflowError):
        return None


def quoted_notice_end(fields, server, *, mission, title=''):
    text = unicodedata.normalize('NFKC', fields['text'])
    article_title = unicodedata.normalize('NFKC', fields['title'])
    if fields['text_truncated'] or CHANGED.search(article_title) or BODY_CHANGED.search(text):
        return None
    if not mission:
        period = _event_period(text, article_title, server, title)
        return _period_end(period, server) if period else None
    section = _mission_section(text, article_title, title)
    if section is None:
        return None
    text, immediate = section
    label = r'(?:【開催期間】|開催期間)' if server == 'jp' else r'\[?(?:(?:Limited[ -]Time )?Mission (?:Period|Duration)|Period)\]?:?'
    labels = list(re.finditer(r'^' + label + r'(?=\s|$)[ \t]*', text, re.I | re.M))
    if len(labels) != 1 or (immediate and labels[0].start() != 0):
        return None
    return _period_end(text[labels[0].end():].lstrip(), server)
