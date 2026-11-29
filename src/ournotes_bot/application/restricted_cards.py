# L3
# Input: Explicit card command and trusted QQ conversation identity.
# Output: A bounded, non-retained text reply.
# Pos: Application; see ../L2-Application.md.
# Effects: Authorized, on-demand Haneoka reads using the configured token file.

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import re

from ..sources.errors import ChartDataError
from ..sources.haneoka.restricted_cards import CardAccessDenied, read_restricted_cards
from .replies import PreparedReply

COMMAND = "查未公开卡"
_USAGE = "用法：/查未公开卡 [日服|国际服] [成员|留影] [ID|页N]"
_ARGS = re.compile(r"(?:(日服|国际服)(?:\s+|$))?(?:(成员|留影)(?:\s+|$))?(?:([1-9][0-9]{0,9})|页([1-9][0-9]{0,3}))?")
_PAGE_SIZE = 10
_HK = timezone(timedelta(hours=8))


def is_restricted_card_command(text):
    heads = text.lstrip(" /／").split(None, 1)
    return bool(heads and heads[0] == COMMAND)


def _title(row):
    value = row.get("cardName") or row.get("prefix") or ""
    if isinstance(value, dict):
        value = value.get("zh-CN") or value.get("zh-TW") or value.get("ja") or value.get("en")
    return " ".join(value.split())[:80] if isinstance(value, str) else ""


def _release_time(row):
    value = row.get("releasedAt")
    try:
        if type(value) in (int, float):
            when = datetime.fromtimestamp(value / 1000 if value >= 100_000_000_000 else value, timezone.utc)
        elif isinstance(value, str):
            when = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        else:
            return ""
    except (ValueError, OverflowError, OSError):
        return ""
    return f"（资料时间 {when.astimezone(_HK):%Y-%m-%d %H:%M}）" if when.tzinfo else ""


def _lookup(token_file, region, card_type, card_id, page):
    resource = "support-cards" if card_type == "留影" else "cards"
    id_field = "supportCardId" if card_type == "留影" else "cardId"
    server = "intl" if region == "国际服" else "jp"
    label = f"{region}未公开{card_type}卡"
    try:
        rows = read_restricted_cards(server, resource, token_file)
    except CardAccessDenied:
        return _reply("Haneoka 未授权访问，请检查令牌权限或有效期。", "data_unavailable")
    except (ChartDataError, OSError, ValueError, RecursionError):
        return _reply("未能读取 Haneoka 未公开卡，请检查令牌文件或稍后重试。", "data_unavailable")

    if card_id:
        rows = tuple(row for row in rows if row[id_field] == int(card_id))
    if not rows:
        return _reply(f"当前资料未找到{label}{f' #{card_id}' if card_id else ''}。", "empty")
    rows = sorted(rows, key=lambda row: row[id_field])
    last_page = (len(rows) + _PAGE_SIZE - 1) // _PAGE_SIZE
    if page > last_page:
        return _reply(f"页码超出范围。共有 {last_page} 页。", "invalid_arguments")
    first = (page - 1) * _PAGE_SIZE
    lines = [f"{label} · {len(rows)} 张 · 第 {page}/{last_page} 页"]
    lines.extend(f"#{row[id_field]} {_title(row)}{_release_time(row)}".rstrip()
                 for row in rows[first:first + _PAGE_SIZE])
    return _reply("\n".join(lines), "success")


def _reply(text, status):
    return PreparedReply(text, business_status=status, parse_origin="direct",
                         processing_route="direct", retain_context=False)


async def prepare_restricted_cards(gate, settings, command, *, kind, conversation_id, user_id, direct):
    token_file = settings.haneoka_token_file
    allowed = (
        kind == "c2c" and user_id == conversation_id and user_id in settings.haneoka_restricted_user_ids
        or kind == "group" and user_id is not None and conversation_id in settings.haneoka_restricted_group_ids
    )
    if token_file is None or not allowed:
        return _reply("此会话未开通未公开卡查询。", "unavailable")
    if not direct:
        return _reply("请单独发送 /查未公开卡。", "invalid_arguments")
    parts = command.lstrip("/／").split(None, 1)
    match = _ARGS.fullmatch(parts[1] if len(parts) == 2 else "")
    if match is None:
        return _reply(_USAGE, "invalid_arguments")
    region, card_type, card_id, page = match.groups()
    result = await gate.run(_lookup, token_file, region or "日服", card_type or "成员", card_id, int(page or 1))
    return replace(result, retain_context=False)
