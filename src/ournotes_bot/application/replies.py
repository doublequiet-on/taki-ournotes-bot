# L3: Shared captured reply preparation, pagination and bounded workers.
# Input: Plain commands, repository/parser and backend-owned contexts.
# Output: PreparedReply/DeliveryCursor; no SDK, upload or send dependency.
# Effects: Existing business/source reads and rendering; fixed replies read packaged images.
from __future__ import annotations
import asyncio
import logging
import re
import time
from functools import partial
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from importlib.resources import files
from ..natural_query.parser import LocalQueryParser
from ..natural_query.query_agent import is_ai_request, query_text
from ..sources.chart_data import ChartDataError, load_chart_data, load_chart_score
from ..commands import (HELP_HEADS, CommandResult, command_help, handle_command, locale_for, page_notice,
                       page_slice, resolve_command, split_commands, split_joined_info_head)
from ..config import QQ_PASSIVE_REPLY_LIMIT, REPLY_ORDER_TIMEOUT_SECONDS
from ..data import DataError, SongRepository
from ..domain.regions import CURRENT_REGION, RANKING_HEADS, REGIONS, catalog_arguments
from ..domain.command_help import Guide
from ..rendering import html_sheet
from ..rendering.help_chart import render_guide
from ..i18n import tr
from ..sources.haneoka.song_traits import describe as describe_song_traits
from ..structured_query import QueryResult, query_page_notice
from ..query.continuation import (QueryContext, catalog_version,
                                  capture_context, execute_followup, parse_operation)
from ..query.entity_lexicon import alias_scope
from ..query.song_metrics import meta_question_text, parse_chat_ranking_question
from ..query.song_analysis_intent import parse_analysis
from ..domain.query_policy import CURRENT_CONTENT_DEADLINE, CURRENT_POLICY, continuation_allowed
from .runtime_tasks import finish_thread
from ..domain.query_images import MAX_IMAGE_BYTES, PRIVATE_IMAGE_BYTES
from ..rendering.image_output import encode_query_image
from ..visuals import (render_card, render_card_list, render_chart, render_song_list,
                      render_support_card, render_support_card_list)



logger = logging.getLogger("ournotes_bot.replies")
PRIVATE_IMAGE_OUTPUT = ContextVar("private_image_output", default=False)
_RENDER_BATCH = ContextVar("render_batch", default=None)
CHAT_TOO_LONG = '这次没能把完整回答精简到一条消息里'


_MENTION_TAG = re.compile(r"<@!?[\w-]+>")
_CHAT_COMMAND = re.compile(r"^((?:<@!?[\w-]+>\s*)*)[/／]聊(?:\s+|$)")
_NO_CAR_QUESTION = re.compile(
    r"(?:ycm|(?:[现現]在)?[还還]?(?:有[车車][吗嗎嘛么麼没沒]|有[没沒]有[车車]))[\s?？!！~～。]*", re.I
)


def command_text(content: str) -> str:
    return _MENTION_TAG.sub('', content).strip()


def chat_command(content: str) -> str | None:
    text = content.strip()
    match = _CHAT_COMMAND.match(text)
    if match:
        return ' '.join(part for part in (match[1].strip(),text[match.end():].strip()) if part)
    return None


def explicit_chat(content: str, *, allow_leading_mentions: bool = True) -> bool:
    if allow_leading_mentions:
        return chat_command(content) is not None
    return bool(re.match(r'^[/／]聊(?:\s|$)', content.strip()))


def named_chat(content: str) -> bool:
    text = command_text(content)
    if not text or text.startswith(('/', '／')) or recognizes_message(text):
        return False
    return bool('立希' in text or re.search(r'(?<![A-Za-z0-9_])taki(?![A-Za-z0-9_])', text, re.I)
                or (text[:4].casefold() == 'taki' and (
                    parse_chat_ranking_question(text) is not None or parse_analysis(text) is not None)))


def chat_text(text: str) -> str:
    """Conversational message ending; preserve internal prose, URLs and code."""
    text = text.rstrip()
    if text.endswith('。'):
        return text[:-1].rstrip()
    if text.endswith('.') and not text.endswith('...') and not re.search(r'https?://\S+$', text):
        return text[:-1].rstrip()
    return text


def command_kind(content: str) -> str:
    """Finite observation categories; never store query arguments or question text."""
    if explicit_chat(content) or named_chat(content):
        return 'chat'
    if is_ai_request(content):
        return 'ask'
    if parse_operation(content) is not None:
        return 'continuation'
    head = content.split(None, 1)[0].lstrip('/／').casefold()
    if head in HELP_HEADS:
        return 'help'
    return {'查卡': 'card', '查曲': 'song',
            '查谱面': 'chart', '查榜线': 'cutoff', '榜线': 'cutoff', '查榜線': 'cutoff', '榜線': 'cutoff',
            '查活动': 'event', '一图流': 'event'}.get(head, 'other')


def regional_command(text: str) -> bool:
    from ..commands import ALIASES
    parts = text.lstrip('/／').split(None, 1)
    head = parts[0].casefold() if parts else ''
    joined = split_joined_info_head(head)
    return (head in ALIASES or head in RANKING_HEADS or joined is not None
            or head in {'查角色', '查卡池', '查活动', 'event', 'イベント', '一图流'})


def catalog_command(text: str) -> bool:
    from ..commands import ALIASES
    head = text.split(None, 1)[0].lstrip('/／').casefold()
    joined = split_joined_info_head(head)
    return (head in ALIASES or head in {"查角色", "查卡池", "查活动", "查竞技场", "查激奏舞台", "查激奏榜线", "event", "イベント"}
            or joined is not None or parse_operation(text) is not None or is_ai_request(text))


def is_no_car_question(command: str) -> bool:
    """Match one cleaned command without reading the sticker at ingress."""
    return _NO_CAR_QUESTION.fullmatch(command) is not None


def recognizes_message(content: str, *, allow_leading_mentions: bool = True) -> bool:
    """Read-only entry recognition; no repository, model, quota or context access."""
    from ..commands import UNAVAILABLE_COMMANDS
    from ..domain.regions import preference_argument
    specials = {"介绍", "about", "简介",
                "语言", "language", "言語", "调试数据", "数据状态", "状态", "版本", "status", "状態"}
    if explicit_chat(content, allow_leading_mentions=allow_leading_mentions):
        return True
    for text in split_commands(content):
        if is_no_car_question(text):
            return True
        head = text.split(None, 1)[0].casefold()
        if (head in HELP_HEADS or text.casefold() in specials or head == "一图流"
                or head in UNAVAILABLE_COMMANDS or preference_argument(text) is not None or catalog_command(text)):
            return True
    return False


def describe(content: str) -> str:
    """Text for the log. Direct commands are shown; /问 bodies stay out of it."""
    cleaned = (content or "").strip()
    if explicit_chat(cleaned) or named_chat(cleaned):
        return f'/聊（{len(cleaned)} 字，正文不记录）'
    if is_ai_request(cleaned):
        return f"/问（{len(cleaned)} 字，正文不记录）"
    return cleaned[:60]


def chart_image(song, charts, locale: str, *, source="moenotes") -> bytes:
    preview = next((chart for chart in charts if chart.difficulty == "EXPERT"), charts[-1] if charts else None)
    score = None
    if preview:
        try:
            if source == "moenotes":
                score = load_chart_score(song, preview)
            else:
                score = load_chart_data(song, preview, source=source).score
        except ChartDataError:
            logger.warning("音符谱面暂不可用：歌曲 %s，难度 %s", song.id, preview.difficulty)

    return render_chart(song, charts, locale, score, preview.difficulty if preview else None)


@dataclass(frozen=True)
class PreparedReply:
    text: str
    image: bytes | None = None
    pages: tuple[PreparedReply, ...] = ()
    complete_text: bool = False
    context: QueryContext | DeliveryCursor | None = None
    budget_label: str = "查榜线"
    fallback_texts: tuple[str, ...] = ()
    business_status: str | None = None
    command_index: int | None = None
    parse_origin: str = 'unknown'
    processing_route: str | None = None
    visible_indices: tuple[int, ...] = ()
    choice_lines: tuple[str, ...] = ()
    layout_version: str = 'prepared-reply/1'
    evidence: tuple = ()
    evidence_deadline: float | None = None  # Monotonic; never extended by delivery/ACK.
    keep_text_lines: bool = False
    image_commands: tuple[str, ...] = ()
    infographic_name: str | None = None
    original_size: bool = False
    is_help: bool = False
    image_note: str = ""

    @property
    def passive_slots(self):
        return max(1, len(self.fallback_texts))

    @property
    def image_caption(self):
        progress = self.context.image_caption if isinstance(self.context, DeliveryCursor) else ''
        return '\n'.join(filter(None, (*self.image_commands, self.image_note, progress))) or ' '


@dataclass(frozen=True)
class DeliveryCursor:
    query_context: QueryContext | None
    remaining: tuple[PreparedReply, ...]
    sent: int
    total: int
    uncertain: bool = False
    origin: str = 'unknown'
    mixed_media: bool = False
    batch_end: int = 0

    @property
    def text_progress(self):
        suffix = '；/继续 发送剩余结果。' if self._show_continue else ''
        return f'\n结果 {self.sent}/{self.total}' + suffix

    @property
    def image_caption(self):
        label = '结果' if self.mixed_media else '图片'
        if self._show_continue:
            suffix = '；/继续 发送剩余结果。' if self.mixed_media else '；/继续 发送其余图片。'
        else:
            suffix = '' if self.remaining else '；本次已全部发送。'
        return f'{label} {self.sent}/{self.total}' + suffix

    @property
    def _show_continue(self):
        return bool(self.remaining and (not self.mixed_media or self.sent >= self.batch_end))

    @property
    def retained_bytes(self):
        return sum(len(p.image or b'') + len(p.text.encode('utf-8')) + len(p.image_note.encode('utf-8')) + sum(len(cmd.encode('utf-8')) for cmd in p.image_commands)
                   for p in self.remaining)


def fallback_cursor(reply, *, text_limit=1800):
    previous=reply.context if isinstance(reply.context,DeliveryCursor) else None
    query=previous.query_context if previous else reply.context
    text = reply.text.removesuffix(previous.text_progress) if previous else reply.text
    fallback = replace(reply, text=text, image=None, context=query, fallback_texts=(), image_commands=(), image_note="")
    pages = _split_reply_text(fallback, text_limit - 100)
    if previous:
        pages += previous.remaining
    return DeliveryCursor(None, pages, 0, len(pages), origin=previous.origin if previous else reply.parse_origin,
                          mixed_media=bool((previous and previous.mixed_media) or any(page.image for page in pages)))


def text_chunks(text,limit=1700):
    return tuple(text[i:i+limit] for i in range(0,len(text),limit)) or ('',)


def _line_chunks(text, limit):
    chunks = []
    pending = ''
    for line in text.splitlines(keepends=True):
        if len(pending) + len(line) > limit and pending:
            chunks.append(pending)
            pending = ''
        if len(line) > limit:
            # Break an oversized line from the right so its ID command stays whole.
            head = len(line) % limit or limit
            sections = (line[:head], *text_chunks(line[head:], limit))
            chunks.extend(sections[:-1])
            line = sections[-1]
        pending += line
    if pending:
        chunks.append(pending)
    return tuple(chunks) or ('',)


def _split_reply_text(reply, limit, *, image_already_prepared=False):
    split = _line_chunks if reply.keep_text_lines else text_chunks
    chunks = split(reply.text, limit)
    if reply.choice_lines:
        choices = dict(zip(reply.choice_lines, reply.visible_indices))
        parts = []
        for text in chunks:
            lines = tuple(line for line in text.splitlines() if line in choices)
            indices = tuple(choices[line] for line in lines)
            parts.append(replace(reply, text=text, context=reply.context if indices else None,
                                 choice_lines=lines, visible_indices=indices))
        return tuple(parts)
    last = len(chunks) - 1
    # Candidate captions follow the matching image. They can retain its row scope.
    keep_scope = image_already_prepared and reply.keep_text_lines and bool(reply.visible_indices)
    return tuple(replace(reply, text=text, context=reply.context if keep_scope or index == last else None,
                         visible_indices=reply.visible_indices if keep_scope or index == last else ())
                 for index, text in enumerate(chunks))


def expand_replies(replies: list[PreparedReply], reserve: int = 0, *, text_limit=1800) -> list[PreparedReply]:
    """Budget a single ordered captured batch, including multi-command overflow."""
    pages=[]
    base=replies[0].context if len(replies)==1 and isinstance(replies[0].context,DeliveryCursor) else None
    for reply in replies:
        for part in reply.pages or (reply,):
            if part.parse_origin == 'unknown' and reply.parse_origin != 'unknown':
                part = replace(part, parse_origin=reply.parse_origin)
            if part.processing_route is None and reply.processing_route is not None:
                part = replace(part, processing_route=reply.processing_route)
            if part.command_index is None and reply.command_index is not None:
                part = replace(part, command_index=reply.command_index)
            if part.business_status is None and reply.business_status is not None:
                part = replace(part, business_status=reply.business_status)
            if not part.evidence and reply.evidence:
                part = replace(part, evidence=reply.evidence)
            if reply.evidence_deadline is not None:
                part=replace(part,evidence_deadline=min(part.evidence_deadline,reply.evidence_deadline)
                             if part.evidence_deadline is not None else reply.evidence_deadline)
            if part.fallback_texts:
                part=replace(part,text='\n'.join(part.fallback_texts),fallback_texts=())
            if part.image is None and len(part.text)>text_limit:
                pages.extend(_split_reply_text(part, text_limit - 100, image_already_prepared=True))
            else:
                pages.append(part)
    available=max(1,QQ_PASSIVE_REPLY_LIMIT-reserve)
    prior=base.sent if base else 0
    keep=bool(base or len(pages)>available or any(r.pages for r in replies))
    if keep and not base:
        # A continuation suffix consumes text capacity too; preserve every character.
        bounded=[]
        for page in pages:
            if page.image is None and len(page.text) > text_limit - 100:
                bounded.extend(_split_reply_text(page, text_limit - 100, image_already_prepared=True))
            else:
                bounded.append(page)
        pages=bounded
    total=base.total if base else len(pages)
    mixed_media = bool((base and base.mixed_media)
                       or (any(page.image for page in pages) and any(page.image is None for page in pages)))
    batch_end = prior + min(available, len(pages))
    origins = {r.parse_origin for r in replies}
    origin = (base.origin if base else 'mixed' if len(replies)>1 else 'unknown' if 'unknown' in origins else
              'model' if 'model' in origins else 'local' if 'local' in origins else 'direct')
    expanded=[]
    for offset,page in enumerate(pages[:available]):
        if keep:
            query=(page.context if isinstance(page.context,QueryContext) else base.query_context if base else None) if len(replies)==1 else None
            cursor = DeliveryCursor(query, tuple(pages[offset+1:]), prior+offset+1, total, origin=origin,
                                    mixed_media=mixed_media, batch_end=batch_end)
            page = replace(page, text=page.text+cursor.text_progress, context=cursor)
        expanded.append(page)
    return expanded


def reserve_progress_slot(parts, *, overflow=False, text_limit=1800):
    """Rebudget captured pages after a hint, keeping each page's entity context."""
    if not parts: return []
    first=parts[0]
    cursor=first.context if isinstance(first.context,DeliveryCursor) else None
    if cursor is not None:
        # The cursor holds the original pages, before display suffixes/cursors.
        pages=[replace(first,text=first.text.removesuffix(cursor.text_progress),context=cursor.query_context),*cursor.remaining]
        if overflow: pages.append(parts[-1])
        origin=cursor.origin
    else:
        pages=list(parts)
        if len(pages)<=QQ_PASSIVE_REPLY_LIMIT-1: return pages
        origin='mixed' if len(pages)>1 else first.parse_origin
    batch=PreparedReply('',pages=tuple(pages),parse_origin=origin,
                        context=DeliveryCursor(None,(),0,len(pages),origin=origin,
                                               mixed_media=bool(cursor and cursor.mixed_media)))
    return expand_replies([batch],reserve=1,text_limit=text_limit)


class QueryGate:
    """Bound in-flight preparation, including callers waiting for a worker."""

    def __init__(self, concurrency: int, queue_limit: int, *, redact: bool = False) -> None:
        if concurrency < 1 or queue_limit < 0:
            raise ValueError("Invalid query gate limits")
        self._workers = asyncio.Semaphore(concurrency)
        self._capacity = concurrency + queue_limit
        self._pending = 0
        self._lock = asyncio.Lock()
        self._render_batches = {}
        self.redact = redact

    @contextmanager
    def public_render_batch(self, scope):
        """Admit peers before they queue for a worker. Only the event loop owns this map."""
        if not html_sheet.enabled():
            yield
            return
        batch, users = self._render_batches.get(scope, (None, 0))
        if batch is None or batch.done.is_set():
            batch, users = html_sheet.RenderBatch(), 0
        self._render_batches[scope] = batch, users + 1
        token = _RENDER_BATCH.set(batch)
        try:
            yield
        finally:
            _RENDER_BATCH.reset(token)
            # An early rejection or cancellation cannot evict a busy producer.
            # Peers already waiting for a worker retain their own references.
            current, users = self._render_batches.get(scope, (None, 0))
            if current is batch:
                if users == 1 or batch.done.is_set():
                    del self._render_batches[scope]
                else:
                    self._render_batches[scope] = batch, users - 1

    async def prepare(self, content: str, repository: SongRepository,
                      ai_parser: LocalQueryParser) -> PreparedReply | None:
        function = partial(prepare_reply, log_content=False) if self.redact else prepare_reply
        return await self._run(function, content, repository, ai_parser)

    async def prepare_followup(self, context, operation, repository):
        return await self._run(prepare_followup, context, operation, repository)

    async def run(self, function, *args):
        """Bound only local resolution or rendering, never model queue/HTTP waits."""
        return await self._run(function, *args)

    async def _run(self, function, *args):
        async with self._lock:
            if self._pending >= self._capacity:
                return PreparedReply("当前查询较多，请稍后重试。")
            self._pending += 1
        try:
            async with self._workers:
                return await finish_thread(function, *args)
        finally:
            async with self._lock:
                self._pending -= 1


class ReplySequencer:
    """Let replies leave in arrival order even though they finish out of order.

    QueryGate leaves the gate the moment a worker frees up, so a slow query
    started first can be overtaken by a faster query that arrived later. In a
    chat that reads as a mix-up: the answer to question two shows up before the
    answer to question one.

    Each inbound message takes a ticket when it arrives and waits for its turn
    before sending. Preparation is untouched, so throughput is unchanged; only
    the sending order is serialized.

    Ordering costs tail latency: a fast query that arrives after a slow one has
    to wait. Set `enabled=False` to trade order back for latency — a ticket is
    then None and every method is a no-op, so callers need no branching.

    Tickets are always released by the caller, and the wait is bounded, so a
    wedged batch degrades to unordered behaviour instead of blocking every
    later reply forever.
    """

    def __init__(self, timeout: float = REPLY_ORDER_TIMEOUT_SECONDS, enabled: bool = True) -> None:
        self._timeout = timeout
        self._enabled = enabled
        self._issued = 0
        self._serving = 0
        self._condition = asyncio.Condition()

    async def issue(self) -> int | None:
        """Take a ticket, or None when ordering is switched off."""
        if not self._enabled:
            return None
        async with self._condition:
            ticket = self._issued
            self._issued += 1
            return ticket

    async def wait_turn(self, ticket: int | None) -> None:
        if ticket is None:
            return
        async with self._condition:
            try:
                await asyncio.wait_for(
                    self._condition.wait_for(lambda: self._serving >= ticket),
                    timeout=self._timeout,
                )
            except (asyncio.TimeoutError, TimeoutError):
                logger.warning("等待发送顺序超时 %ss；本次提前发送，避免后续回复被阻塞",
                               f"{self._timeout:g}")

    async def release(self, ticket: int | None) -> None:
        if ticket is None:
            return
        async with self._condition:
            self._serving = max(self._serving, ticket + 1)
            self._condition.notify_all()


async def prepare_commands(commands: list[str], gate: "QueryGate", repository: SongRepository,
                           ai_parser: LocalQueryParser, limit: int, *, observe=None, prepare=None, text_limit=1800) -> tuple[list["PreparedReply"], int]:
    """Prepare several commands concurrently and return replies in asked order.

    Preparation is bounded by `gate`, so a burst queues instead of swamping the
    machine, while `gather` keeps the results aligned with `commands` — the
    delivery order therefore follows what the user asked for rather than which
    query happened to finish first. One failing command cannot drop the others.

    Returns (replies, overflow) where overflow counts commands beyond `limit`.
    """
    selected = commands[:limit]
    async def prepare_one(command):
        if len(commands) > 1 and parse_operation(command) is not None:
            return PreparedReply("连续查询请单独发送；同一条消息中的新查询和续查不会按依赖链执行。")
        return await prepare(command) if prepare is not None else await gate.prepare(command, repository, ai_parser)
    results = await asyncio.gather(
        *(prepare_one(command) for command in selected),
        return_exceptions=True,
    )
    replies: list[PreparedReply] = []
    if observe is not None:
        observe([('unavailable' if isinstance(result, BaseException) else result.business_status or 'unknown')
                 if result else 'unknown' for result in results])
    for index, result in enumerate(results):
        if isinstance(result, BaseException):
            logger.error("查询结果准备失败；错误类型=%s", type(result).__name__)
            continue
        if result:
            replies.append(replace(result, command_index=index))
    overflow = max(0, len(commands) - limit)
    return expand_replies(replies, reserve=int(bool(overflow)),text_limit=text_limit), overflow


def image_from_result(result: QueryResult | CommandResult | None,
                       repository: SongRepository, locale: str) -> bytes | None:
    if isinstance(result, QueryResult) and result.spec.field:
        return None
    if result is not None and result.catalog is not None:
        answer = result.catalog
        if answer.error or not answer.cards:
            return None
        req = answer.request
        if req.mode == "art":
            from ..rendering.card_visuals import art
            return art(answer.cards[0])
        if req.mode == "detail":
            render = render_support_card if req.support else render_card
            return render(answer.cards[0], locale)
        render = render_support_card_list if req.support else render_card_list
        return render(answer.visible, req.query, locale) if answer.visible else None
    if result is not None and result.song_selection is not None:
        answer = result.song_selection
        visible = page_slice(answer.songs, answer.page)
        return render_song_list(visible, answer.request.query, locale) if visible else None
    if isinstance(result, QueryResult):
        spec = result.spec
        if spec.intent == "song":
            songs = result.songs
            visible = page_slice(songs, spec.page)
            return render_song_list(visible, spec.query_label(), locale,
                                    page_notice("songs", spec.query_label(), spec.page, len(songs), locale)) if visible else None
        if spec.intent == "chart":
            chart = result.chart
            return chart_image(chart[0], chart[1], locale, source=repository.chart_source) if chart else None
        if spec.intent == "card":
            if (spec.skill_query or spec.skill_kind) and not repository.member_skill_index_ready():
                return None
            cards = result.cards
            if not cards:
                return None
            if spec.subject and spec.subject.kind == "card":
                return render_card(repository.card_with_detail(cards[0]), locale)
            visible = page_slice(cards, spec.page)
            return render_card_list(visible, spec.query_label(), locale,
                                    query_page_notice(spec, len(cards), locale)) if visible else None
        if spec.intent == "support_card":
            cards = result.support_cards
            if not cards:
                return None
            if spec.subject and spec.subject.kind == "support_card":
                return render_support_card(repository.support_card_with_detail(cards[0]), locale)
            visible = page_slice(cards, spec.page)
            return render_support_card_list(
                visible, spec.query_label(), locale,
                query_page_notice(spec, len(cards), locale),
            ) if visible else None
        return None
    if result is None:
        return None
    kind, query, difficulty = result.parsed
    if kind == "songs":
        songs = result.songs
        visible = page_slice(songs, int(difficulty))
        return render_song_list(visible, query, locale, page_notice(kind, query, int(difficulty), len(songs), locale)) if visible else None
    if kind == "chart":
        songs = result.songs
        if not songs:
            return None
        charts = tuple(chart for chart in songs[0].charts if difficulty is None or chart.difficulty == difficulty)
        return chart_image(songs[0], charts, locale, source=repository.chart_source)
    if kind == "cards":
        cards = result.cards
        if not cards:
            return None
        if query.isdigit() and cards[0].id == int(query):
            return render_card(repository.card_with_detail(cards[0]), locale)
        visible = page_slice(cards, int(difficulty))
        return render_card_list(visible, query, locale, page_notice(kind, query, int(difficulty), len(cards), locale)) if visible else None
    if kind == "support_cards":
        cards = result.support_cards
        if not cards:
            return None
        if query.isdigit() and cards[0].id == int(query):
            return render_support_card(repository.support_card_with_detail(cards[0]), locale)
        visible = page_slice(cards, int(difficulty))
        return render_support_card_list(
            visible, query, locale, page_notice(kind, query, int(difficulty), len(cards), locale)
        ) if visible else None
    return None


def easter_egg_reply(content: str) -> PreparedReply | None:
    """Match an entire command and use only bundled images."""
    commands = split_commands(content)
    if len(commands) != 1:
        return None
    if is_no_car_question(commands[0]):
        asset, fallback = "no-car.png", "没有车"
    elif re.fullmatch(r"查卡\s+947", commands[0]):
        asset, fallback = "card-947.png", None
    else:
        return None
    try:
        image = files("ournotes_bot").joinpath(f"platforms/qq/assets/{asset}").read_bytes()
    except OSError as exc:
        logger.warning("彩蛋图片读取失败：%s (%s)", asset, type(exc).__name__)
        return PreparedReply(fallback or "彩蛋图片暂时不可用，请稍后重试。")
    return PreparedReply(fallback or "彩蛋图片发送失败，请稍后重试。", image)


@contextmanager
def _captured_query(repository, *, enabled=True):
    capture = getattr(repository, 'capture_query_view', None)
    enabled = enabled and getattr(repository, 'data_source', None) == 'haneoka' and callable(capture)
    with alias_scope(enabled=enabled):
        yield capture() if enabled else repository


def _help_reply(topic: Guide | str) -> PreparedReply:
    image = None
    if isinstance(topic, Guide):
        text = topic.text()
        try:
            image = render_guide(topic)
        except (OSError, ValueError) as exc:
            logger.warning("帮助图生成失败 command=%s error=%s", topic.command, type(exc).__name__)
    else:
        text = topic
    return PreparedReply(text, image, complete_text=True, keep_text_lines=True, is_help=True,
                         parse_origin='direct', processing_route='direct')


def prepare_reply(content: str, repository: SongRepository,
                   ai_parser: LocalQueryParser, *, log_content: bool = True, outcome=None,
                   catalog_before=None) -> PreparedReply | None:
    commands = split_commands(content)
    if len(commands) == 1 and (topic := command_help(commands[0])) is not None:
        return _help_reply(topic)
    region, command = None, content
    if (len(commands) == 1 and regional_command(commands[0])
            and commands[0].split(None, 1)[0] not in RANKING_HEADS):
        try:
            region, command = catalog_arguments(commands[0])
        except ValueError as exc:
            return PreparedReply(str(exc), business_status='invalid_arguments',
                                 parse_origin='direct', processing_route='direct')
    easter_egg = easter_egg_reply(command)
    if easter_egg is not None:
        return replace(easter_egg, original_size=True, parse_origin='direct', processing_route='direct')
    if region is None:
        with _captured_query(repository, enabled=not is_ai_request(content)) as view:
            return _prepare_reply(content, view, ai_parser, log_content=log_content,
                                  outcome=outcome, catalog_before=catalog_before)
    temporary = region != CURRENT_REGION.get()
    token = CURRENT_REGION.set(region)
    try:
        infographic = infographic_reply(command)
        if infographic is not None:
            return infographic
        with _captured_query(repository) as view:
            if region.catalog != 'jp':
                view = regional_view(view, region)
                if isinstance(view, PreparedReply):
                    return view
            prepared = _prepare_reply(command, view, ai_parser, log_content=log_content,
                                      outcome=outcome, catalog_before=catalog_before,
                                      date_region=region if command != commands[0] else None)
            if temporary and prepared is not None:
                return pin_link_region(prepared, region.code)
            return prepared
    finally:
        CURRENT_REGION.reset(token)


def needs_regional_catalog(content):
    if CURRENT_REGION.get().catalog == 'jp':
        return False
    # Rankings and song metrics read independent snapshots. An unavailable
    # static catalog must not prevent either query.
    from ..natural_query.on_query import public_information_command
    from ..query.event_cutoff_query import parse_natural_cutoff
    question = query_text(content)
    command = public_information_command(question)
    if command:
        return command.lstrip('/／').split(None, 1)[0] not in RANKING_HEADS
    return parse_natural_cutoff(question) is None and meta_question_text(question) is None


def regional_view(repository, region):
    select = getattr(repository, 'for_query_region', None)
    if callable(select):
        try:
            return select(region)
        except DataError as exc:
            logger.warning('区服资料不可用 region=%s error=%s', region.code, type(exc.__cause__).__name__)
    return PreparedReply(f'{region.label}暂无资料', business_status='data_unavailable',
                         parse_origin='direct', processing_route='direct')


_COPYABLE = re.compile(r'(?m)(^\s*| · | → )(/(?:查卡池|查活动|查角色|查卡|查留影卡|查曲|查谱面|查卡面|查留影卡面)) (?=\d+\b|角色=)')


def pin_link_region(reply, code):
    # Keep explicit cross-server selections when the player copies a numeric link.
    def pin(text):
        return _COPYABLE.sub(lambda m: f'{m[1]}{m[2]} {code} ', text)

    return replace(reply, text=pin(reply.text), image_commands=tuple(map(pin, reply.image_commands)),
                   fallback_texts=tuple(map(pin, reply.fallback_texts)),
                   pages=tuple(pin_link_region(page, code) for page in reply.pages))


def infographic_reply(content):
    commands = split_commands(content)
    if len(commands) != 1 or commands[0].split(None, 1)[0] != '一图流':
        return None
    if commands[0] != '一图流':
        return PreparedReply('用法：/一图流 [日服/港澳台服/韩服/英服]', business_status='invalid_arguments',
                             parse_origin='direct', processing_route='direct')
    region = CURRENT_REGION.get()
    from ..config import runtime_data_dir
    from ..sources.activity_infographic_store import ActivityInfographicStore
    try:
        store = ActivityInfographicStore(runtime_data_dir() / 'activity-infographic', region.code)
        text, image, status, name = store.lookup_with_name()
    except (OSError, ValueError, TypeError) as exc:
        logger.warning('活动一图流读取失败 type=%s', type(exc).__name__)
        text, image, status, name = f'{region.label}活动一图流暂时不可用，请稍后重试。', None, 'data_unavailable', None
    preview = bool(name and name.endswith(("-preview.jpg", "-preview.png")))
    return PreparedReply(text, image, complete_text=True, business_status=status, infographic_name=name,
                         image_note="预览版，部分内容待补。" if preview else "",
                         parse_origin='direct', processing_route='direct')


def _prepare_reply(content, repository, ai_parser, *, log_content, outcome, catalog_before, date_region=None):
    if is_ai_request(content) and CURRENT_POLICY.get().natural_query == 'off':
        outcome = ai_parser.answer_with_outcome(content, repository)
        return PreparedReply(outcome.text, business_status=outcome.code.value, parse_origin='policy',processing_route='local')
    started = time.monotonic()

    def elapsed() -> float:
        return (time.monotonic() - started) * 1000

    try:
        before = catalog_version(repository) if catalog_before is None else catalog_before
        if is_ai_request(content):
            outcome = outcome if outcome is not None else ai_parser.answer_with_outcome(content, repository)
            reply, result = outcome.text, outcome.result
            origin = outcome.state.parse_origin
            route = outcome.state.processing_route
        else:
            origin = 'direct'
            route = 'direct'
            result = resolve_command(content, repository, date_region=date_region)
            reply = handle_command(content, repository, resolved=result)
    except Exception as exc:
        logger.error("查询结果生成失败；错误类型=%s 耗时=%.0fms", type(exc).__name__, elapsed())
        return PreparedReply("查询暂时失败，请稍后重试。")
    if not reply:
        logger.info("未识别为查询，不回复；内容=%s", describe(content) if log_content else '[redacted]')
        return None
    candidate = capture_context(result, repository, catalog_before=before, complete=True)
    if candidate is not None:
        candidate = replace(candidate, origin=origin, locale=locale_for(content))
    short = None
    if is_ai_request(content) and isinstance(result, CommandResult) and result.activity is not None:
        from ..natural_query.on_query import activity_time_field
        field = activity_time_field(outcome.state.question, repository)
        if field:
            short = activity_time_reply(result.activity, field)
    prepared = (PreparedReply(short, complete_text=True) if short is not None else
                render_prepared(reply, result, repository, locale_for(content), candidate))
    prepared = bind_info_expiry(prepared, result)
    prepared = replace(prepared, business_status=prepared.business_status or getattr(result, 'status', None),
                       parse_origin=origin, processing_route=route)
    logger.info("查询完成；内容=%s 文本=%d字 图片=%s 耗时=%.0fms",
                describe(content) if log_content else '[redacted]', len(reply),
                f"{len(prepared.image):,}B" if prepared.image else "无", elapsed())
    return prepared


def activity_time_reply(answer, field):
    """Use the captured schedule, including its timezone and source warnings."""
    if answer.status != 'success' or field == 'calendar':
        return answer.text
    schedules = [(view, row.schedule) for view in answer.views for row in view.rows if row.schedule]
    label = '结束' if field == 'end' else '开始'
    if len(schedules) != 1:
        return f'当前资料还不能确定活动的{label}时间，请稍后再查。'
    view, schedule = schedules[0]
    value = schedule.end if field == 'end' else schedule.start
    if not value or value == '未知':
        text = f'《{view.title}》的{label}时间暂未提供。'
    else:
        text = f'《{view.title}》的{label}时间是 {value}（{schedule.zone}）。'
        if field == 'end' and schedule.status == '进行中' and not schedule.stale and schedule.end_reminder:
            text += '\n' + schedule.end_reminder
        elif schedule.status == '已结束':
            text += '\n这期活动已经结束了。'
        elif schedule.status == '尚未开始':
            text += '\n这期活动还没开始。'
    # Keep the region, source and any incomplete/stale-data notice from this same result.
    return '\n'.join((text, view.subtitle, *view.footer))


def prepare_followup(context, operation, repository):
    if isinstance(context,DeliveryCursor) and context.origin == 'mixed' and operation.kind == 'continue':
        if context.uncertain:
            return PreparedReply('上一张图片的发送回执不确定，暂不自动重发，请重新查询。')
        remaining = tuple(part if continuation_allowed(part.parse_origin) else
            PreparedReply('当前策略不允许继续此前 /查 结果，请重新发送直接查询。',parse_origin='policy')
            for part in context.remaining)
        return PreparedReply('',pages=remaining,context=replace(context,remaining=remaining),parse_origin='mixed')
    if not continuation_allowed(getattr(context, 'origin', 'unknown')):
        return PreparedReply('当前 /查 策略不允许继续此来源的旧结果，请重新发送直接查询。')
    origin = getattr(context, 'origin', 'unknown')
    if isinstance(context,DeliveryCursor):
        if context.uncertain:
            return PreparedReply('上一张图片的发送回执不确定，暂不自动重发，请重新查询。')
        if operation.kind == 'continue':
            return (PreparedReply('',pages=context.remaining,context=context) if context.remaining
                    else PreparedReply('本次查询的图片已经全部发送。',context=context.query_context))
        context=context.query_context
        if context is None:
            return PreparedReply('此结果支持 /继续；选择卡牌或歌曲请先查询对应列表。')
    if operation.kind == 'continue':
        return PreparedReply('本次查询的图片已经全部发送。',context=context)
    if not isinstance(context, QueryContext):
        return PreparedReply('这条结果没有可选实体，请发送完整查询。')
    region = REGIONS[context.region]
    token = CURRENT_REGION.set(region)
    try:
        with _captured_query(repository, enabled=context.meta is None) as view:
            if context.meta is None and region.catalog != 'jp':
                view = regional_view(view, region)
                if isinstance(view, PreparedReply):
                    return view
            return _prepare_selected_followup(context, operation, view, origin)
    finally:
        CURRENT_REGION.reset(token)


def _prepare_selected_followup(context, operation, repository, origin):
    from ..structured_query import answer_for
    try:
        outcome = execute_followup(context, operation, repository)
        if isinstance(outcome, str):
            return PreparedReply(outcome, business_status=getattr(outcome, 'status', None),
                                 parse_origin=origin, processing_route='continuation')
        result, candidate = outcome
        if candidate is not None:
            candidate = replace(candidate, origin=origin)
        if isinstance(result, QueryResult):
            text = answer_for(result.spec, repository, locale=context.locale, result=result)
        else:
            text = handle_command("/查曲", repository, resolved=result)
        prepared = render_prepared(text, result, repository, context.locale, candidate)
        return replace(prepared, business_status=prepared.business_status or result.status,
                       parse_origin=origin,processing_route='continuation')
    except Exception as exc:
        logger.error("续查准备失败；错误类型=%s", type(exc).__name__)
        return PreparedReply("查询暂时失败，请稍后重试。")


def visual_asset(url,size):
    from ..visuals import load_visual_asset
    from ..sources.moenotes_events import is_event_artwork_url, download_event_artwork
    if is_event_artwork_url(url):
        return load_visual_asset(url,size,fetch=download_event_artwork)
    return load_visual_asset(url,size)


def _art_bytes(url, size=None):
    """The HTML templates choose dimensions. Keep the source bytes and the request's policy."""
    from ..visuals import encoded_visual_asset
    from ..sources.moenotes_events import is_event_artwork_url, download_event_artwork
    fetch = download_event_artwork if url and is_event_artwork_url(url) else None
    return encoded_visual_asset(url, fetch=fetch)


def _capture(sheet, *, candidate=None, locale=None, catalog=None, chart_version=()):
    private = PRIVATE_IMAGE_OUTPUT.get()
    batch = _RENDER_BATCH.get()
    if (batch is None or private or CURRENT_POLICY.get().haneoka_unpublished
            or candidate is None or chart_version is None
            or getattr(catalog, 'cache_state', None) not in ('fresh', 'cached')):
        return html_sheet.render_html(sheet, private=private)
    identity = (CURRENT_REGION.get().code, locale, candidate.version, chart_version)
    return html_sheet.render_html(sheet, batch=batch, identity=identity, deadline=CURRENT_CONTENT_DEADLINE.get())


def _capture_ranking(sheet, *, arena=None):
    """A separately deployed renderer may still have the previous leaderboard templates."""
    try:
        return _capture(sheet)
    except (html_sheet.HtmlRenderError, ConnectionError, FileNotFoundError) as exc:
        from ..rendering.ranking_html_assets import artwork_time
        if not artwork_time(1) or sheet.template not in {"cutoff", "arena-rank"}:
            raise
        logger.warning("榜单模板不可用，改用本地绘图，错误类型=%s", type(exc).__name__)
        if sheet.template == "arena-rank":
            from ..rendering.arena_layout import render_captured_panel
            return render_captured_panel(arena, sheet)
        if sheet.model.get("mode") == "watch":
            from ..rendering.watch_pillow import render
        else:
            from ..rendering.ranking_layout import render_sheet as render
        return render(sheet)


def _chart_choices(result):
    return getattr(getattr(result, "query_spec", None), "intent", None) == "chart"


def _chart_choice_page(songs, start, locale, candidate, image=None):
    from ..data import localized_text

    indices = tuple(range(start + 1, start + len(songs) + 1))
    lines = tuple(" ".join(
        f"{i}. ID {song.id} {localized_text(song, 'title', locale)} · {localized_text(song, 'band', locale)}".split()
    ) for i, song in zip(indices, songs))
    action = tr(locale, "chart_list_actions")
    return PreparedReply("\n".join((*lines, action)), image, context=candidate, visible_indices=indices,
                         choice_lines=lines, keep_text_lines=True, image_commands=(action,) if image else ())


def _image_note(*lines):
    text = '\n'.join(dict.fromkeys(line for line in lines if line and line.strip()))
    return text if len(text) <= 500 else "部分资料待核对；可用文字查询查看详情。"


def complete_list_reply(result,repository,locale,candidate):
    if result is None or result.status != 'success':
        return None
    if isinstance(result,QueryResult) and result.spec.field:
        return None
    from .reply_preparation import captured_catalog_notice
    notice=captured_catalog_notice(result,locale)
    catalog_note = notice if not result.catalog or result.catalog.cache_notice.strip() else ''
    cards=();songs=();label=''
    if result.catalog is not None:
        answer=result.catalog
        if answer.request.mode != 'list':return None
        cards=answer.cards;label=answer.request.query
    elif result.song_selection is not None:
        songs=result.song_selection.songs;label=result.song_selection.label
    elif isinstance(result,QueryResult):
        if result.spec.intent == 'chart' or (result.spec.subject and result.spec.subject.kind in {'song','card','support_card'}):return None
        cards=result.cards or result.support_cards;songs=result.songs;label=result.spec.query_label()
    elif result.parsed[0] in {'songs','cards','support_cards'}:
        kind,label,_=result.parsed
        if kind!='songs' and label.isdigit():return None
        cards=result.cards or result.support_cards;songs=result.songs
    else:return None
    page=(result.catalog.request.page if result.catalog else result.song_selection.page if result.song_selection else
          result.spec.page if isinstance(result,QueryResult) else int(result.parsed[2] or 1))
    if page<1 or page>max(1,(len(cards or songs)+15)//16):return None
    if cards:
        from ..rendering.catalog_layout import render_list
        characters=result.catalog.request.filters.character if result.catalog else ()
        bands=result.catalog.request.filters.band if result.catalog else ()
        days = result.catalog.release_days if result.catalog else None
        options = dict(characters=characters, bands=bands,
                       live_details=bool(result.catalog and result.catalog.request.has_live_details))
        if days is not None:
            options.update(release_days=days, date_label=result.catalog.date_label)
        if html_sheet.enabled():
            from ..rendering.card_list_html import build_card_list
            from ..rendering.card_rows import rows
            from ..rendering.readable_pages import ImagePart
            records = tuple(c for g in rows(cards, characters=characters, bands=bands, release_days=days) for c in g.cards)
            sheet = build_card_list(cards, locale, load=_art_bytes, **options)
            image = _capture(sheet, candidate=candidate, locale=locale, catalog=result.catalog)
            parts, ranges = (ImagePart(image, 0, len(records)),), ((0, len(records)),)
        else:
            parts, records, ranges = render_list(cards, label, locale, load=visual_asset, **options)
    elif songs:
        from ..rendering.song_layout import render_list
        records = tuple(songs)
        dated = {'date_label': result.date_label} if getattr(result, 'date_label', '') else {}
        if html_sheet.enabled():
            from ..rendering.song_html import build_song_list
            from ..rendering.readable_pages import ImagePart
            from ..sources.haneoka.transport import public_http_scope
            sheet = build_song_list(records, label, locale, load=_art_bytes,
                                    load_scope=public_http_scope, **dated)
            image = _capture(sheet, candidate=candidate, locale=locale, catalog=None if notice else repository)
            parts, ranges = (ImagePart(image, 0, len(records)),), ((0, len(records)),)
        else:
            parts, ranges = render_list(songs, label, locale, load=visual_asset, **dated)
    else:return None
    if candidate is not None and not candidate.complete:
        candidate=capture_context(result,repository,catalog_before=candidate.version[0],complete=True)
    if candidate is not None:
        # Preserve the original difficulty/selection metadata while aligning IDs.
        by_id={v.entity_id:v for v in candidate.visible}
        candidate=replace(candidate,visible=tuple(by_id[r.id] for r in records))
    pages=[]
    from ..data import localized_text
    for part,(start,stop) in zip(parts,ranges):
        ctx=replace(candidate,visible=candidate.visible[:stop]) if candidate else None
        if _chart_choices(result):
            pages.append(_chart_choice_page(records[start:stop], start, locale, ctx, part.image))
            continue
        text='\n'.join(f'{i+1}. ID {r.id} '+localized_text(r,'title',locale)+' · '+
                       (localized_text(r,'character',locale)+'\n'+'\n'.join(localized_text(skill,'description',locale) for skill in r.skills)
                        if hasattr(r,'skills') else localized_text(r,'band',locale)+' · '+' / '.join(f'{ch.difficulty} {ch.level:g} ({ch.notes if ch.notes is not None else "?"} Note)' for ch in r.charts)
                        +'\n'+describe_song_traits(r))
                       for i,r in enumerate(records[start:stop],start))
        total=len({r.id for r in records})
        text+=f'\n共 {total} 条，本图 {start+1}–{stop}。'
        if len(records)>total:
            text+='\n多人留影按相关角色分别展示，同一卡牌不重复计入总数；本图区间为展示位置。'
        note = catalog_note
        if cards:
            from ..query.card_catalog import catalog_notice
            text += catalog_notice(records)
            visible_cards = records[start:stop]
            if any(c.catalog.get('detail_stale') for c in visible_cards):
                note = _image_note(note, '部分技能资料为旧缓存。')
            needs_live_detail = bool(result.catalog and result.catalog.request.has_live_details)
            if any(c.catalog.get('detail_loaded') is False
                   or needs_live_detail and not c.catalog.get('detail_loaded') for c in visible_cards):
                note = _image_note(note, '部分卡牌技能暂不可用。')
        if notice:text+='\n'+notice
        if songs and not cards:
            text += "\n" + tr(locale, "song_list_actions")
        indices = tuple(range(start+1,stop+1))
        candidate_list = result.catalog is not None and result.catalog.is_candidate_list
        pages.append(PreparedReply(text,part.image,context=ctx,visible_indices=indices,
                                   keep_text_lines=candidate_list, image_note=note))
        if result.catalog is not None:
            choices = result.catalog.candidate_choices(records[start:stop], locale)
            if choices:
                pages.append(PreparedReply(choices, context=ctx, visible_indices=indices, keep_text_lines=True))
    return pages[0] if len(pages)==1 else PreparedReply('',pages=tuple(pages),context=candidate)


def detail_card(result, repository):
    if result is None or result.status!='success':return None
    card=None
    if result.catalog is not None:
        return result.catalog.cards[0] if result.catalog.request.mode=='detail' else None
    elif isinstance(result,QueryResult):
        if result.spec.field or not result.spec.subject:return None
        if result.spec.intent=='card' and result.cards:card=repository.card_with_detail(result.cards[0])
        if result.spec.intent=='support_card' and result.support_cards:card=repository.support_card_with_detail(result.support_cards[0])
    elif result.parsed[0] in {'cards','support_cards'} and result.parsed[1].isdigit():
        if result.cards:card=repository.card_with_detail(result.cards[0])
        elif result.support_cards:card=repository.support_card_with_detail(result.support_cards[0])
    return card


def complete_detail_reply(result,repository,locale,candidate):
    card = detail_card(result, repository)
    if card is None:return None
    from ..query.card_catalog import detail_text
    from ..rendering.card_detail_layout import render
    from .reply_preparation import captured_catalog_notice
    notice=captured_catalog_notice(result,locale)
    text = detail_text(card, locale)+('\n'+notice if notice else '')
    warning = notice if result.catalog and result.catalog.cache_notice.strip() else ""
    note = _image_note(warning, "技能资料为旧缓存。" if card.catalog.get('detail_stale') else '')
    if html_sheet.enabled():
        from ..data import SupportCard
        catalog = repository.capture_catalog()
        if isinstance(card, SupportCard):
            from ..rendering.support_detail_html import build_support_detail
            sheet = build_support_detail(card, _art_bytes, locale, activities=catalog.activities)
        else:
            from .member_html import build_member_detail
            sheet = build_member_detail(card, catalog.source_snapshot, locale, load=_art_bytes)
        image = _capture(sheet, candidate=candidate, locale=locale, catalog=result.catalog) if sheet else None
        return PreparedReply(text, image, context=candidate, image_note=note)
    parts = render(card, locale, load=visual_asset)
    pages = tuple(PreparedReply(text, p.image, context=candidate, image_note=note) for p in parts)
    return pages[0] if len(pages) == 1 else PreparedReply(text, pages=pages, context=candidate)


def _chart_coverage_limits(score, skills):
    from ..rendering.song_art import score_present
    from ..rendering.song_detail_layout import seconds_at

    if not score_present(score):
        return ()
    end = max((node["t"] for note in score["notes"] for node in note.get("node", [note])), default=0)
    ticks = [*sorted(skills), end]
    times = [seconds_at(t, score["events"]["bpm"]) for t in ticks]
    return tuple(round(stop - start, 3) for start, stop in zip(times, times[1:]))


def complete_chart_reply(result, repository, locale, candidate):
    if result is None:
        return None
    if isinstance(result,QueryResult):
        if result.spec.field or result.spec.intent!='chart' or result.chart is None:return None
        song, charts = result.chart
        difficulty = result.spec.difficulty
        mirror = result.spec.chart_mirror
        coverage = result.spec.chart_coverage
    else:
        if result.parsed[0]!='chart' or not result.songs:return None
        song = result.songs[0]
        difficulty = result.parsed[2]
        charts = tuple(c for c in song.charts if difficulty is None or c.difficulty == difficulty)
        mirror = result.chart_mirror
        coverage = result.chart_coverage
    from ..application.reply_preparation import prepare_chart_reply
    from ..i18n import tr
    from ..rendering.chart_layout import render
    from ..rendering.image_output import ImageBudgetError
    from ..rendering.labels import label as ui_label

    prepared = prepare_chart_reply(song, charts, repository.chart_source, locale,
                                   load_score=load_chart_score, load_data=load_chart_data)
    text = prepared.text
    if mirror:
        text += "\n" + ui_label("镜像谱面", locale)
    if coverage:
        text += "\n" + tr(locale, "chart_coverage_requested", seconds="/".join(f"{v:g}" for v in coverage))

    if prepared.score is None:
        if prepared.preview:
            return PreparedReply("暂无资料", context=candidate)
        if difficulty and difficulty != "ALL":
            reason = tr(locale, "chart_difficulty_missing", difficulty=difficulty)
        else:
            reason = tr(locale, "chart_catalog_empty")
        if coverage:
            reason += "\n" + tr(locale, "chart_coverage_not_applied")
        return PreparedReply(text + "\n" + reason, context=candidate)

    skills = prepared.score.get("events", {}).get("skill", ())
    if coverage and len(skills) != len(coverage):
        reason = ui_label("此谱面有 {count} 个技能点位，无法应用五段覆盖时间。", locale).format(count=len(skills))
        return PreparedReply(text + "\n" + reason, context=candidate, business_status="data_unavailable")
    if len(skills) == 5:
        limits = _chart_coverage_limits(prepared.score, skills)
        if not limits:
            return PreparedReply(text + "\n" + tr(locale, "chart_clock_missing"), context=candidate,
                                 business_status="data_unavailable")
        unit = "s" if locale == "en" else "秒"
        exceeded = [f"S{i} {limit:g}{unit}" for i, (duration, limit) in
                    enumerate(zip(coverage or (5,) * 5, limits), 1) if duration > limit]
        if exceeded:
            reason = tr(locale, "chart_coverage_exceeded", limits=" / ".join(exceeded))
            return PreparedReply(text + "\n" + reason, business_status="invalid_arguments")
    try:
        args = prepared.song, prepared.charts, prepared.score, prepared.preview, prepared.locale
        options = dict(mirror=mirror, skill_durations=coverage)
        if html_sheet.enabled():
            from ..rendering.song_html import build_chart
            sheet = build_chart(*args, load=_art_bytes, **options)
            pages = (_capture(sheet, candidate=candidate, locale=locale, catalog=repository,
                              chart_version=prepared.chart_version),) if sheet else ()
        else:
            pages = render(*args, load=visual_asset, **options)
    except Exception as exc:
        logger.warning("谱面图片生成失败，改用文字；错误类型=%s", type(exc).__name__)
        key = "chart_image_budget" if isinstance(exc, ImageBudgetError) else "chart_image_failed"
        return PreparedReply(text + "\n" + tr(locale, key, difficulty=prepared.preview), context=candidate)
    if not pages:
        return PreparedReply("暂无资料", context=candidate)
    replies = tuple(PreparedReply(text, image, context=candidate, image_note=_image_note(prepared.notice)) for image in pages)
    return replies[0] if len(replies) == 1 else PreparedReply('', pages=replies, context=candidate)


def song_detail_reply(result,repository,locale,candidate):
    if result is None or len(result.songs)!=1 or result.catalog:return None
    if result.song_selection and (not result.song_selection.direct or len(result.song_selection.request.ids) > 1):
        return None
    song=result.songs[0]
    if isinstance(result,QueryResult):
        if result.spec.intent!='song' or result.spec.field or not result.spec.subject or result.spec.subject.kind!='song':return None
    elif result.parsed[0] != 'songs' or _chart_choices(result):
        return None
    from .reply_preparation import captured_catalog_notice, prepare_song_reply
    from ..rendering.song_detail_layout import render
    warning = captured_catalog_notice(result, locale)
    prepared = prepare_song_reply(song, repository.chart_source, locale, catalog_notice=warning,
                                  load_score=load_chart_score, load_data=load_chart_data)
    args = prepared.song, prepared.score, prepared.locale
    options = dict(band_logos=prepared.band_logos)
    if html_sheet.enabled():
        from ..rendering.song_html import build_song_detail
        sheet = build_song_detail(*args, load=_art_bytes, **options)
        image = _capture(sheet, candidate=candidate, locale=locale, catalog=None if warning else repository,
                         chart_version=prepared.chart_version) if sheet else None
    else:
        image = render(*args, load=visual_asset, **options)
    unavailable = '\n'.join(filter(None, ('暂无资料', warning)))
    return PreparedReply(prepared.text if image else unavailable, image, context=candidate,
                         image_note=_image_note(prepared.notice))



def bind_info_expiry(prepared, result):
    if isinstance(result, CommandResult):
        info = result.activity if result.activity is not None else result.info
        expiry = getattr(info, 'evidence_expires_at', None)
        if expiry is not None:
            deadline = time.monotonic() + max(0, expiry-time.time())
            return replace(prepared, evidence_deadline=min(deadline, prepared.evidence_deadline)
                           if prepared.evidence_deadline is not None else deadline)
    return prepared


async def private_image_copy(reply: PreparedReply) -> PreparedReply:
    if reply.original_size or not reply.image or len(reply.image) <= PRIVATE_IMAGE_BYTES:
        return reply
    try:
        data = await finish_thread(partial(encode_query_image, private=True), reply.image)
        return replace(reply, image=data)
    except (OSError, ValueError) as exc:
        logger.warning("私聊整图编码失败，交由上传失败流程处理；错误类型=%s", type(exc).__name__)
        return reply


def _rendered_image_copy(part: PreparedReply, *, private: bool, artwork: bool) -> PreparedReply:
    if not part.image or part.original_size:
        return part
    if artwork:
        return replace(part, original_size=True)
    if len(part.image) <= (PRIVATE_IMAGE_BYTES if private else MAX_IMAGE_BYTES):
        return part
    try:
        return replace(part, image=encode_query_image(part.image, private=private))
    except (OSError, ValueError) as exc:
        logger.warning("查询整图编码失败，改用文字；错误类型=%s", type(exc).__name__)
        return replace(part, image=None)


def render_prepared(reply, result, repository, locale, candidate=None):
    from ..rendering.haneoka_theme import game_assets
    from ..sources.haneoka.game_assets import asset_bytes
    from ..config import runtime_data_dir
    with game_assets(lambda name: asset_bytes(name, runtime_data_dir() / 'game-assets')):
        prepared = render_prepared_inner(reply, result, repository, locale, candidate)
    artwork = result is not None and result.catalog is not None and result.catalog.request.mode == "art"
    private = PRIVATE_IMAGE_OUTPUT.get()
    if prepared.pages:
        pages = tuple(_rendered_image_copy(part, private=private, artwork=artwork) for part in prepared.pages)
        prepared = replace(prepared, pages=pages)
    else:
        prepared = _rendered_image_copy(prepared, private=private, artwork=artwork)
    return bind_info_expiry(prepared, result)


def render_prepared_inner(reply, result, repository, locale, candidate=None):
    is_info = isinstance(result, CommandResult) and (result.info is not None or result.activity is not None)
    try:
        if isinstance(result, CommandResult) and result.watch is not None:
            from .watch_reply import render_watch
            if result.watch.message:
                return PreparedReply(reply, complete_text=True)
            rendered = render_watch(result.watch, repository, load=_art_bytes,
                                    capture=_capture_ranking if html_sheet.enabled() else None)
            pages = tuple(PreparedReply(text, image, complete_text=True, keep_text_lines=True)
                          for text, image in rendered)
            if len(pages) == 1:
                return pages[0]
            return PreparedReply(reply, pages=pages, complete_text=True)
        if isinstance(result, CommandResult) and result.skill_table is not None:
            from ..rendering.skill_table import build_sheet, render
            table = result.skill_table
            if not table.sections:
                return PreparedReply(reply)
            if html_sheet.enabled():
                image = _capture(build_sheet(table, locale, load=_art_bytes))
            else:
                image = render(table, load=visual_asset)
            return PreparedReply(reply, image, complete_text=True, keep_text_lines=True,
                                 image_note=_image_note(table.notice))
        if isinstance(result, QueryResult) and result.meta is not None:
            from ..rendering.song_metrics_layout import render, LAYOUT_VERSION
            answer = result.meta
            parts = render(answer, load=visual_asset)
            if not parts:
                return PreparedReply(answer.text(), complete_text=True)
            from ..domain.meta_query import FIELDS
            missing = answer.coverage.missing_fields
            note = _image_note('缺失：' + '、'.join(f'{FIELDS[field].label} {count}' for field, count in missing)) if missing else ''
            pages = tuple(PreparedReply(answer.text(p.start,p.stop), p.image, image_note=note,
                context=replace(candidate, visible=candidate.visible[:p.stop]) if candidate and not candidate.selected else candidate,
                layout_version=LAYOUT_VERSION,
                visible_indices=() if candidate and candidate.selected else tuple(range(p.start+1,p.stop+1))) for p in parts)
            return pages[0] if len(pages)==1 else PreparedReply(reply,pages=pages,context=candidate)

        if is_info:
            from ..rendering.info_layout import render_info
            answer = result.info if result.info is not None else result.activity
            if answer.catalog_only:
                return PreparedReply(answer.public_text, complete_text=True)
            is_activity = result.activity is not None
            prefixes = (('/查活动 ', '/查榜线 ', '/查卡池 ') if is_activity else
                        ('/查卡池 ', '/查活动 ', '/查卡 ', '/查留影卡 ') if result.parsed[0] == 'gacha' else ())
            related_commands = {row.command for view in answer.views for row in view.rows
                                if row.command.startswith(prefixes)}
            if is_activity:
                related_commands.update(row.command for view in answer.views for row in view.rows
                                        if row.kind == 'links' and row.command.startswith('/查曲 '))
            pages = []
            options = {}
            arena = answer.views[0].arena if answer.views else None
            if arena:
                from ..sources.haneoka.arena_profiles import profile_thumbnail
                options['load_profile'] = profile_thumbnail
            if html_sheet.enabled():
                capture = partial(_capture_ranking, arena=arena) if arena and arena.standings else _capture
                options.update(capture=capture, art=_art_bytes, locale=locale)
            note_parts = []
            for view in answer.views:
                sheet = view.activity_sheet or view.gacha_sheet
                if sheet:
                    note_parts.extend(sheet.missing)
                    if sheet.stale:
                        note_parts.append("使用旧缓存，开放状态可能已变化。")
                if result.parsed[0] == 'character':
                    note_parts.extend(view.visual_footer or ())
                    note_parts.extend(line for line in view.footer if '旧缓存' in line or '尚未保存' in line)
                if result.parsed[0] == 'gacha':
                    note_parts.extend(line for line in view.visual_footer or () if line.startswith('另有 '))
                if view.arena and view.arena.standings is not None:
                    from ..rendering.arena_rank_html import arena_image_notes
                    note_parts.extend(arena_image_notes(view))
            note = _image_note(*note_parts)
            rendered = render_info(answer, load=visual_asset, **options)
            for page in rendered:
                if result.parsed[0] == 'character':
                    commands = page.commands
                else:
                    commands = tuple(dict.fromkeys(line for line in page.text.splitlines()
                                                   if line in related_commands))
                page_reply = PreparedReply(page.text, page.image, complete_text=True, keep_text_lines=True,
                                           image_note=note)
                caption = '\n'.join(commands)
                # Leave room for the platform mention, material URL and continuation count.
                if len(caption) <= 1000:
                    pages.append(replace(page_reply, image_commands=commands))
                elif any(v.activity_sheet or v.gacha_sheet for v in answer.views):
                    # Every ID is on this single sheet. Keep the full command list
                    # in text fallback without introducing a second reply page.
                    pages.append(page_reply)
                else:
                    pages.extend((page_reply, PreparedReply(caption, keep_text_lines=True)))
            if pages:
                return pages[0] if len(pages) == 1 else PreparedReply(reply, pages=tuple(pages), complete_text=True)
            return PreparedReply(answer.text, complete_text=True, keep_text_lines=True)
        full = None if result is not None and result.cutoff is not None else (song_detail_reply(result, repository, locale, candidate) or
                complete_list_reply(result, repository, locale, candidate) or
                complete_detail_reply(result, repository, locale, candidate) or
                complete_chart_reply(result, repository, locale, candidate))
        if full is not None:
            return full
        if result is not None and result.cutoff is not None:
            from ..rendering.event_cutoff_visuals import load_artwork
            from ..rendering.cutoff_html import cutoff_notice
            from ..rendering.ranking_layout import render, captured_text
            from ..sources.haneoka.ranking_art import cards_for, bands_for
            from ..sources.haneoka.arena_profiles import profile_thumbnail
            answer=result.cutoff
            reply=captured_text(answer)
            if answer.message or answer.request.numeric_only or not answer.event:
                return PreparedReply(reply, complete_text=True)
            note = cutoff_notice(answer)
            capture=getattr(repository, 'capture_catalog', None)
            saved=capture().source_snapshot if capture is not None else None
            from ..data import Card, SupportCard
            from ..sources.moenotes_events import display_time, zone_label
            records=cards_for(saved,answer.event.server)
            catalogs=tuple({key:cls(**value) for key,value in rows.items()} for cls,rows in zip((Card,SupportCard),records))
            assets=load_artwork(repository.event_cutoffs,answer.event,(answer.event.banner,*(b.song.jacket for b in answer.boards)))
            try:
                options = dict(assets=assets, catalogs=catalogs, load_profile=profile_thumbnail,
                               song_bands=bands_for(saved, answer.event.server),
                               display_time=display_time, server_label=answer.total_region_label,
                               timezone_label=zone_label(answer.event.server))
                if html_sheet.enabled():
                    from ..rendering.cutoff_html import cutoff_sheets
                    images = tuple(_capture_ranking(sheet) for sheet in cutoff_sheets(answer, load=_art_bytes, **options))
                    if not images or not all(images):
                        return PreparedReply(reply, complete_text=True)
                    if len(images) == 1:
                        return PreparedReply(reply, images[0], complete_text=True, image_note=note)
                    return PreparedReply(reply, pages=tuple(PreparedReply(reply, image, image_note=note)
                                                            for image in images))
                pages = render(answer, load=visual_asset, **options)
            finally:
                for asset in assets.values():
                    if asset is not None:asset.close()
            if len(pages) == 1:
                return PreparedReply(pages[0].text, pages[0].image, complete_text=True, image_note=note)
            if pages:
                return PreparedReply(reply, pages=tuple(PreparedReply(page.text, page.image, image_note=note)
                                                        for page in pages))
            return PreparedReply(reply, complete_text=True)
        image = image_from_result(result, repository, locale)
    except Exception as exc:
        logger.warning("图片生成失败，改用文字；错误类型=%s", type(exc).__name__)
        image = None
        if isinstance(result, CommandResult) and (result.skill_table is not None or result.watch is not None):
            return PreparedReply(reply, complete_text=True, keep_text_lines=True)
        if _chart_choices(result) and result.songs:
            return _chart_choice_page(result.songs, 0, locale, candidate)
        reply, candidate = complete_fallback(reply, result, locale, candidate, repository)
    if (image is None and result is not None and result.catalog is not None
            and result.catalog.request.mode == "art" and not result.catalog.error):
        reply += "\n卡面图片暂不可用，请稍后重试。"
    return PreparedReply(reply, image, complete_text=is_info or result is not None and result.cutoff is not None,
                         context=candidate, keep_text_lines=is_info or bool(
                             result and result.catalog and result.catalog.is_candidate_list))


def complete_fallback(reply, result, locale, candidate, repository):
    """A failed renderer must not restore the former first-page truncation."""
    if isinstance(result, CommandResult):
        answer = result.info if result.info is not None else result.activity
        if answer is not None:
            return answer.text, candidate
    if result is not None and result.cutoff is not None:
        from ..rendering.ranking_layout import captured_text
        return captured_text(result.cutoff), candidate
    if result is None or result.status != 'success':
        return reply, candidate
    if isinstance(result, QueryResult) and result.spec.field:
        return reply, candidate
    if result.cutoff is not None:
        from ..rendering.ranking_layout import captured_text
        return captured_text(result.cutoff), candidate
    card = detail_card(result, repository)
    if card is not None:
        from ..query.card_catalog import detail_text
        from .reply_preparation import captured_catalog_notice
        notice=captured_catalog_notice(result,locale)
        return detail_text(card, locale)+('\n'+notice if notice else ''), candidate
    from ..data import localized_text
    cards = result.cards or result.support_cards
    songs = result.songs
    if result.catalog is not None:
        if result.catalog.request.mode == 'art':
            return reply, candidate
        cards = result.catalog.cards
    if result.song_selection is not None:
        songs = result.song_selection.songs
    if cards:
        from ..rendering.catalog_layout import ordered
        records = cards if result.catalog and result.catalog.release_days is not None else ordered(cards)
        rows = [f'{i}. ID {card.id} '+localized_text(card,'title',locale)+' · '+
                localized_text(card,'character',locale)+'\n'+'\n'.join(
                    localized_text(skill,'name',locale)+'：'+localized_text(skill,'description',locale)
                    for skill in card.skills) for i,card in enumerate(records,1)]
    elif songs:
        records = songs
        rows = [f'{i}. ID {song.id} '+localized_text(song,'title',locale)+' · '+
                localized_text(song,'band',locale)+'\n'+' / '.join(
                    f'{chart.difficulty} {chart.level:g} · {chart.notes if chart.notes is not None else "?"} Note'
                    for chart in song.charts)+'\n'+describe_song_traits(song)
                for i,song in enumerate(records,1)]
    else:
        return reply, candidate
    if candidate is not None:
        choices = {choice.entity_id:choice for choice in candidate.visible}
        candidate = replace(candidate,visible=tuple(choices[r.id] for r in records))
    from ..query.card_catalog import catalog_notice
    from .reply_preparation import captured_catalog_notice
    notice=captured_catalog_notice(result,locale)
    choices = result.catalog.candidate_choices(records, locale) if result.catalog is not None else ''
    text = '\n\n'.join(rows) + f'\n共 {len(records)} 条。'
    if cards:
        text += catalog_notice(records)
    if notice:
        text += '\n' + notice
    if choices:
        text += '\n' + choices
    kind = result.spec.intent if isinstance(result, QueryResult) else result.parsed[0]
    if songs and not cards and kind in {'song', 'songs'}:
        text += '\n' + tr(locale, 'song_list_actions')
    return text, candidate
