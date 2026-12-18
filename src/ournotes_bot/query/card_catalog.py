# L3
# Input: 筛选文本、可见图鉴、成员／SNAP 模式和卡面请求。
# Output: CardRequest 与 CardAnswer；直接指令单张详情、多张完整列表，结构化请求保留原有分页。
# Pos: Query / Deterministic 的成员卡与 SNAP 确定性筛选及展示模式选择；见 L2-2.md。
# Effects/Dependencies: 实体解析可读别名 JSON；详情路径可经仓库补全详情，不调用模型或绘图。

"""Platform independent card catalog: validated filters, complete sets and output modes."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date

from ..domain.attributes import ATTRIBUTE_NAMES, attribute_id
from ..domain.card_query import CardFilters, CardRequest, CastGroup, SnapshotCast
from ..domain.skill_facts import skill_ids
from ..data import SupportCard, localized_text, normalize, character_identity
from .card_titles import related_titles, title_matches
from .release_query import release_query
from .entity_lexicon import card_alias_spellings, resolve_exact_alias, resolve_character_fragment, CharacterAmbiguity
from .skill_filters import looks_like_skill, match_skill_terms, parse_skill_term, validate_skill_terms

RARITIES = {"R": 2, "SR": 3, "SSR": 4, "EX": 10, "BD": 20}
TYPES = ATTRIBUTE_NAMES
MEMBER_LIVE = {"score": "分数提升", "life": "LIFE回复", "judgement": "判定强化"}
LIVE = {**MEMBER_LIVE, "duration": "技能延长", "life_guard": "LIFE减少无效"}
PAGE_SIZE = 16
_FIELDS = {"稀有度": "rarity", "星级": "rarity", "rarity": "rarity",
           "颜色": "type", "属性": "type", "类型": "type", "type": "type",
           **dict.fromkeys(("分类", "分類", "获取", "獲取", "获取方式", "獲取方式", "获取分类", "獲取分類"), "acquisition"),
           "乐队": "band", "band": "band", "角色": "character", "character": "character",
           "live": "live", "击奏": "gekisou", "激奏": "gekisou", "gekisou": "gekisou",
           "得意": "tags", "得意乐曲": "tags", "tags": "tags"}
_CHARACTER_ID_FIELDS = {"角色id", "characterid"}
_DIRECT_FIELDS = {**_FIELDS, "卡名": "title", "id": "id", "演出": "live", "队长": "leader",
                  "活动": "activity", "活动名": "activity", "卡池": "gacha", "卡池名": "gacha"}
_LEADER_TYPES = {"同色", "同技", "同激", "异色"}
_LIVE_SHORT = {"分卡": "score", "奶卡": "life", "判卡": "judgement"}
_LIVE_NAMES = {label.casefold(): category for category, label in LIVE.items()}
_SNAP_LIVE_ALIASES = {**_LIVE_SHORT, "延长": "duration", **_LIVE_NAMES}
_JUST_WINDOW = "just_window_expand"
_BARE_FIELDS = {"id", "演出", "队长", "live", "激奏", "击奏", "gekisou", "技能"}
_SKILL_ID = re.compile(r"(技能|演出|队长|live|激奏|击奏|gekisou)(?:id|#)(\d*)", re.I)
_CARD_ID = re.compile(r"(?:id\s*[:=]?\s*|#)?([1-9][0-9]{0,15})", re.I)
_CAST_COUNT = {**{f"{n}人": i for i, n in enumerate("一二三四五", 1)},
               **{f"{n}人": n for n in range(1, 6)}, "单人": 1, "双人": 2, "两人": 2,
               "多人": "multiple", "合照": "multiple"}
_CAST_BANDS = {"同团": "same", "同队": "same", "跨团": "cross", "跨队": "cross"}
_LIVE_CONDITION_LABELS = {
    "zh": {"life": "血量加分", "perfect": "PERFECT加分"},
    "en": {"life": "LIFE threshold", "perfect": "PERFECT bonus"},
    "ja": {"life": "LIFE条件", "perfect": "PERFECT加点"},
}
_SEPARATORS = ",，、|/或"
_NAME_END = re.compile(rf"(?=$|[\s{re.escape(_SEPARATORS)}])")
_MEMBER_FIELD = re.compile(rf"([^\s=:<>{re.escape(_SEPARATORS)}]+)\s*[=:]\s*")
_WORD = re.compile(rf"[^\s{re.escape(_SEPARATORS)}]+")
_PLAIN_TITLE_WORD = rf'[^\s=:"{re.escape(_SEPARATORS)}]+'
_MULTIWORD_TITLE = re.compile(rf"{_PLAIN_TITLE_WORD}(?:\s+{_PLAIN_TITLE_WORD})+")
_QUOTES = {'"': '"', "'": "'", "“": "”", "‘": "’", "「": "」", "『": "』"}
_PAGE = re.compile(r"(?:页|page|ページ)\s*\d+$|第\s*\d+\s*页$|^(?:页|第|page|ページ)$", re.I)
_UNRESTRICTED = {"全部", "不限", "すべて"}
_COLOURS = {"红": 1, "蓝": 2, "绿": 3, "黄": 4, "紫": 5}
_RARITY_NUMBER = r"[0-9零〇一二两三四五六七八九十百.]+"
_MEMBER_RARITY = re.compile(
    rf"(?:星(?:级)?{_RARITY_NUMBER}|[★☆]+(?:{_RARITY_NUMBER})?|"
    rf"(?:至少|至多|最多|不低于|不高于|超过|低于|高于|大于|小于|[<>≤≥+\-])?"
    rf"{_RARITY_NUMBER}(?:[\-~至到]{_RARITY_NUMBER})?(?:星(?:级)?|[★☆]|-?stars?)"
    r"(?:及?以上|及?以下|以内|起)?)", re.I)


# The API value "limited" selects one type. The Chinese umbrella keywords also include birthdays and DreamFes.
_ACQUISITION_ALIASES = {
    alias: kind for kind, aliases in {
        "permanent": "permanent perm 常驻 常駐 常驻卡 常駐卡 普池 普池卡 无期限 無期限",
        "limited": "limited lim 期限 普通限定",
        "birthday": "birthday 生日限定 生日 生日卡 生限 bd",
        "event": "event 活动 活動 活动卡 活動卡 活动奖励 活動獎勵 活动报酬 活動報酬 活卡",
        "pass": "pass 通行证 通行證 通行证卡 通行證卡",
        "gift": "gift 赠送 贈送 赠送卡 贈送卡 赠卡 贈卡 赠品 贈品 配布",
        "dreamfes": "dreamfes dreamfestival dfes df fes fes限定 梦限 夢限 梦祭 夢祭 梦祭限定 夢祭限定 梦幻fes 夢幻fes",
        "campaign": "campaign collab 联动 聯動 联动卡 聯動卡 联动限定 聯動限定 合作卡 联名合作 聯名合作",
        "unknown": "unknown 未知 未分类 未分類 分类未确认 分類未確認",
    }.items() for alias in aliases.split()
}
_LIMITED_GROUP = {"限定", "限定卡", "期间限定", "期間限定"}
_ACQUISITION_TYPES = frozenset(_ACQUISITION_ALIASES.values())


def _acquisition_values(value, field):
    if field not in (None, "acquisition") or value in _UNRESTRICTED:
        return ()
    if value in _LIMITED_GROUP:
        return ("limited", "birthday", "dreamfes")
    token = value.casefold()
    if token == "bd" and field is None:
        return ()  # Bare BD is a rarity in the existing grammar.
    if token in _ACQUISITION_ALIASES:
        return (_ACQUISITION_ALIASES[token],)
    if field == "acquisition":
        raise ValueError(f"无法识别获取分类“{value}”；例如 分类=期限 或 分类=通行证,赠送。")
    return ()


class UnknownCardEntity(ValueError):
    """An untyped value can still be a member card title."""


def rarity_name(card):
    names = {2: "R", 3: "SR", 4: "SSR"}
    if isinstance(card, SupportCard):
        names[10] = "EX"
    else:
        names[20] = "BD"
    return names.get(card.rarity, f"未知稀有度({card.rarity})")


def labels(card):
    cats = card.catalog.get("categories", {})
    def label(key):
        values = cats.get(key) or [None]
        return "/".join("不适用" if v == "not_applicable" else
                        (LIVE.get(v, "分类未确认") if key == "live" else v or "分类未确认") for v in values)
    return label("live"), label("gekisou")


@dataclass(frozen=True)
class CardAnswer:
    request: CardRequest
    cards: tuple = ()
    error: str = ""
    status: str = "success"
    cache_state: str = 'unknown'
    date_label: str = ''
    release_days: dict[int, date] | None = None

    @property
    def cache_notice(self):
        return '\n当前使用旧缓存；未命中不代表最新资料不存在。' if self.cache_state == 'stale' else ''

    def __post_init__(self):
        if self.status == "success" and not self.cards:
            object.__setattr__(self, "status", "invalid_arguments" if self.error else "empty")

    @property
    def visible(self):
        if self.request.direct:
            return self.cards
        start = (self.request.page - 1) * PAGE_SIZE
        return self.cards[start:start + PAGE_SIZE] if self.request.page > 0 else ()

    @property
    def footer(self):
        req, total = self.request, len(self.cards)
        if req.direct:
            return f"共 {total} 张。" + catalog_notice(self.cards) + self.cache_notice
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        question = f"/问 {'留影卡' if req.support else '成员卡'} {req.query}".rstrip()
        if not 1 <= req.page <= pages:
            return f"页码超出范围，共 {pages} 页。发送 {question} 页1"
        start = (req.page - 1) * PAGE_SIZE + 1 if total else 0
        text = f"共 {total} 张 · 第 {req.page}/{pages} 页 · 本页 {start}–{min(req.page * PAGE_SIZE, total)}"
        if req.page < pages:
            text += f"\n下一页：{question} 页{req.page + 1}"
        if any(c.catalog.get("detail_stale") for c in self.cards):
            text += "\n部分详情使用上次有效缓存。"
        return text + self.cache_notice

    @property
    def is_candidate_list(self):
        req = self.request
        return not req.direct and req.mode == "list" and (req.matched_title_ids is not None or req.has_live_details)

    def live_match_label(self, card, locale="zh"):
        req = self.request
        if not req.has_live_details:
            return ""
        bands = card.catalog.get("live_score_bands") or ()
        if req.live_score_ranges:
            values = _matching_score_bands(bands, req)
            matched = "/".join(f"+{value / 100:g}%" for value in values)
        else:
            conditions = {band["condition"] for band in bands}
            names = _LIVE_CONDITION_LABELS.get(locale, _LIVE_CONDITION_LABELS["zh"])
            matched = "/".join(names[key] for key in req.live_conditions if key in conditions)
        label = {"en": "Matched", "ja": "該当"}.get(locale, "命中")
        return f"{label} {matched}" if matched else ""

    def live_evidence(self, card, locale="zh"):
        marker = self.live_match_label(card, locale)
        if not marker:
            return ""
        text = card.catalog.get("live_score_summary", "") if locale == "zh" else ""
        if not text:
            skill = next((skill for skill in card.skills if skill.kind == "liveSkill"), None)
            text = localized_text(skill, "description", locale) if skill else ""
        text = " ".join(text.split())
        return f"Lv.5 · {marker} · {text}" if text else f"Lv.5 · {marker}"

    def candidate_choices(self, cards, locale="zh"):
        if not self.is_candidate_list:
            return ""
        lines = []
        for card in cards:
            line = f"{localized_text(card, 'title', locale)} · ID {card.id}"
            evidence = self.live_evidence(card, locale)
            if evidence:
                line += " · " + evidence
            lines.append(f"{line} · {self.request.command} {card.id}")
        return "\n".join(lines)

    def text(self, locale="zh"):
        if self.error:
            return self.error + self.cache_notice
        req = self.request
        title = "留影卡（SNAP）" if req.support else "角色卡"
        if not self.cards:
            return f"{title}：未找到符合条件的卡牌。条件：{req.query or '不限'}（未放宽筛选）" + self.cache_notice
        if req.mode == "detail":
            return detail_text(self.cards[0], locale) + self.cache_notice
        if req.mode == "art":
            return f"{title} ID {self.cards[0].id} · 完整卡面" + self.cache_notice
        lines = [f"{title}列表 · 条件：{req.query or '不限'}"]
        for index, card in enumerate(self.visible, 1):
            live, gek = labels(card)
            text = (f"{index:02d}. ID {card.id} · {rarity_name(card)} · {TYPES.get(card.card_type, '未知类型')} · "
                    f"{localized_text(card, 'character', locale)} · {localized_text(card, 'title', locale)}"
                    f"\n  LIVE {live} / 击奏 {gek}")
            evidence = self.live_evidence(card, locale)
            if evidence:
                text += "\n  " + evidence
            if self.is_candidate_list:
                text += f"\n  {req.command} {card.id}"
            lines.append(text)
        lines.append(self.footer)
        if req.direct:
            return "\n".join(lines)
        if any(not c.catalog.get("detail_loaded") for c in self.cards):
            lines.append("部分技能资料未获取，未知分类不会当作无技能。")
        lines.append("按稀有度降序、ID升序；查询详情请指定ID。")
        return "\n".join(lines)


def _entity(value, dimension, repository):
    found = set()
    for c in repository.cards:
        for kind, field_name in (("character", "character"), ("band", "band")):
            names = [getattr(c, field_name), *c.localized.get(field_name, {}).values()]
            if (dimension is None or kind == dimension) and normalize(value) in {normalize(n) for n in names}:
                found.add((kind, character_identity(c.character) if kind == "character" else c.band))
    for c in repository.support_cards:
        if dimension in {None, "character"}:
            found.update(("character", character_identity(n)) for n in c.characters if normalize(n) == normalize(value))
        if dimension in {None, "band"}:
            found.update(("band", n) for n in c.catalog.get("bands", []) if normalize(n) == normalize(value))
    if len(found) == 1:
        return next(iter(found))
    if len(found) > 1:
        raise ValueError(f"名称“{value}”有歧义，请显式指定角色=或乐队=。")
    match = resolve_exact_alias("card", value, repository)
    if match.ambiguous:
        raise ValueError(f"名称“{value}”有歧义，请使用完整角色名或乐队名。")
    if match.entity and match.entity.kind in {"character", "band"}:
        if dimension and match.entity.kind != dimension:
            raise ValueError(f"“{value}”不是{dimension}条件。")
        return match.entity.kind, str(match.entity.value)
    if dimension != "band":
        fragment = resolve_character_fragment(value, repository)
        if fragment:
            return "character", fragment
    # Built-in civil/stage-name equivalence is also used by old commands.
    from ..data import resolve_character_alias
    alias = resolve_character_alias(value)
    if alias and dimension != "band":
        return "character", alias.display
    raise UnknownCardEntity(f"无法识别筛选值“{value}”；请使用已收录的角色/乐队简称或完整名称。")


def card_entity_filters(value, repository, *, support=False, dimension=None):
    """Resolve one model-proposed entity, not a filter expression."""
    value = unicodedata.normalize("NFKC", value).strip()
    if dimension is None and value.isdecimal():
        return CardFilters(title_ids=(int(value),))
    try:
        kind, name = _entity(value, dimension, repository)
        return CardFilters(**{kind: (name,)})
    except ValueError:
        if dimension is not None:
            raise
        source = repository.support_cards if support else repository.cards
        exact = tuple(c.id for c in source if normalize(value) in
                      {normalize(c.title), *(normalize(n) for n in c.localized.get("title", {}).values())})
        alias = resolve_exact_alias("support_card" if support else "card", value, repository)
        if not alias.ambiguous and alias.entity and alias.entity.kind == ("support_card" if support else "card"):
            exact = tuple(c.id for c in source if c.id == alias.entity.value)
        if not exact:
            raise
        return CardFilters(title_ids=tuple(dict.fromkeys(exact)))


def _card_titles(card):
    return (card.title, *card.localized.get("title", {}).values())


def _exact_card_ids(value, repository, *, support=False):
    source = repository.support_cards if support else repository.cards
    kind = "support_card" if support else "card"
    alias = resolve_exact_alias(kind, value, repository)
    if not alias.ambiguous and alias.entity and alias.entity.kind == kind:
        return [card.id for card in source if card.id == alias.entity.value]
    needle = normalize(value)
    return [card.id for card in source if any(normalize(name) == needle for name in _card_titles(card))]


def _legacy_bare_filter(value):
    upper = value.upper()
    if upper in RARITIES or re.search(r"星|[★☆]|-?stars?$", value, re.I):
        return "rarity"
    if value.removesuffix("色") in _COLOURS or (value.endswith("色") and not value.endswith("角色")):
        return "type"
    if upper in {"JUST", "COMBO", "LUCK"}:
        return "gekisou"
    return None


def _card_filter(value, key, repository, *, support=False):
    from ..commands import split_card_rarity
    upper = value.upper()
    if key == "rarity":
        if value in {"2", "3", "4"}:
            rarity = int(value)
        elif upper in RARITIES:
            rarity = RARITIES[upper]
        else:
            try:
                rest, rarity = split_card_rarity(value)
            except ValueError:
                raise ValueError("请指定 SSR/SR/R（兼容四/三/二星旧别名）；不支持稀有度范围。") from None
            if rest or rarity is None:
                raise ValueError("未知稀有度；角色卡可用 BD/SSR/SR/R，SNAP 可用 EX/SSR/SR/R。")
        if rarity == 10 and not support:
            raise ValueError("EX 仅在 SNAP 数据中已核实，角色卡不支持 EX 筛选。")
        if rarity == 20 and support:
            raise ValueError("BD 仅在角色卡数据中已核实，SNAP 不支持 BD 筛选。")
        return "rarity", rarity
    if key == "type":
        color = attribute_id(value)
        if color is None:
            raise ValueError(f"未知颜色“{value}”，可用红、蓝、绿、黄、紫。")
        return "type", color
    if key == "live":
        category = {**_LIVE_NAMES, "分数up": "score", "スコアアップ": "score", "スコアup": "score",
                    "life回復": "life", "life恢复": "life", "回复": "life",
                    "判定強化": "judgement", "life減少無效": "life_guard"}.get(value.casefold())
        if not category:
            choices = LIVE if support else MEMBER_LIVE
            raise ValueError(f"未知LIVE分类“{value}”，可用{'、'.join(choices.values())}。")
        if not support and category not in MEMBER_LIVE:
            raise ValueError(f"{LIVE[category]}目前仅在 SNAP 的 LIVE 支援中核实。")
        return key, category
    if key == "gekisou":
        if upper not in {"JUST", "COMBO", "LUCK"}:
            raise ValueError(f"未知击奏分类“{value}”，可用 JUST、COMBO、LUCK。")
        return "gekisou", upper
    if key == "leader":
        if value not in _LEADER_TYPES:
            raise ValueError(f"无法识别队长类型“{value}”，可用同团、同色、同技、同激、异色。")
        return key, value
    if key == "tags":
        if support:
            raise ValueError("SNAP 数据没有已核实的得意乐曲字段。")
        available = {k: names for c in repository.cards for k, names in c.catalog.get("tags", {}).items()}
        found = [k for k, names in available.items() if normalize(value) in {normalize(n) for n in names.values()}]
        if not found:
            _, band = _entity(value, "band", repository)
            found = [k for k, names in available.items() if normalize(band) in {normalize(n) for n in names.values()}]
        if len(found) != 1:
            raise ValueError("得意乐曲标签不存在或映射不完整；未扩大筛选范围。")
        return key, found[0]
    return _entity(value, key, repository)


def _card_parts(query, repository, titles, related, *, support):
    names = set(card_alias_spellings(support=support))
    for card in repository.cards:
        names.update((card.character, card.band))
        names.update(card.localized.get("character", {}).values())
        names.update(card.localized.get("band", {}).values())
        if not support:
            for tag_names in card.catalog.get("tags", {}).values():
                names.update(tag_names.values())
    for card in repository.support_cards:
        names.update(card.characters)
        names.update(card.catalog.get("bands", ()))
    names = {normalize(name) for name in names if name}
    all_titles = {name for row in titles.values() for name in row}
    all_titles.update(name for section in related.values() for name in section)
    max_name = max(map(len, names | all_titles), default=0)
    after_title = False
    start = 0
    while start < len(query):
        if query[start].isspace():
            start += 1
            continue
        if query[start] in _QUOTES:
            stop = query.find(_QUOTES[query[start]], start + 1)
            if stop < 0:
                raise ValueError("卡名引号未闭合。")
            yield "quoted", query[start + 1:stop]
            start, after_title = stop + 1, False
            continue
        field = _MEMBER_FIELD.match(query, start)
        name_end = start
        if not (field and field[1].casefold() in _DIRECT_FIELDS) and query[start] not in _SEPARATORS:
            for boundary in _NAME_END.finditer(query, start + 1):
                stop = boundary.start()
                if query[stop - 1].isspace():
                    continue
                candidate = query[start:stop]
                spelling = normalize(candidate)
                if not spelling:
                    continue
                if support and "+" in candidate:
                    joined = re.sub("^(?:仅|纯|all)", "", spelling).split("+")
                    if all(name in names for name in joined):
                        name_end = stop
                        continue
                if len(spelling) > max_name and "+" not in candidate:
                    break
                if spelling in names or spelling in all_titles:
                    name_end = stop
                elif ((after_title or _MULTIWORD_TITLE.fullmatch(candidate) and re.search("[a-z]", candidate, re.I))
                      and any(spelling in title for title in all_titles)):
                    name_end = stop
        if name_end > start:
            end, kind = name_end, "value"
        elif field:
            end, kind = field.end(), "field"
        elif query[start] in _SEPARATORS:
            end, kind = start + 1, "separator"
        else:
            end, kind = _WORD.match(query, start).end(), "value"
        word = field[1] if kind == "field" else query[start:end]
        yield kind, word
        after_title = kind == "field" and _DIRECT_FIELDS.get(word) in {"title", "activity", "gacha"}
        start = end


def _cast_groups(value, repository, dimension):
    prefix = re.match(r"仅|纯|all", value, re.I)
    names = value[prefix.end():] if prefix else value
    by_kind = {}
    for word in names.split("+"):
        word = word.strip()
        if not word:
            raise ValueError(f"出镜条件“{value}”缺少角色或乐队。")
        kind, name = _entity(word, dimension, repository)
        by_kind.setdefault(kind, set()).add(normalize(name))
    if prefix and len(by_kind) > 1:
        raise ValueError("查询条件存在冲突。限定出镜范围时请只写角色或只写乐队。")
    return [CastGroup(kind, frozenset(group), bool(prefix)) for kind, group in by_kind.items()]


def _snapshot_cast(filters, groups, counts, bands):
    if not (groups or counts or bands):
        return None
    for kind in {group.kind for group in groups}:
        for name in filters.pop(kind, ()):
            groups.append(CastGroup(kind, frozenset((normalize(name),))))
    relation = next(iter(bands), None)
    if len(bands) > 1 or (relation and set(counts) == {1}):
        raise ValueError("查询条件存在冲突。")
    for kind in ("character", "band"):
        choices = [g for g in groups if g.kind == kind]
        if not choices:
            continue
        if kind == "character":
            def allows_count(group):
                size = len(group.names)
                if not group.exclusive:
                    return not counts or "multiple" in counts or size <= max(counts)
                if relation and size == 1:
                    return False
                return not counts or size in counts or ("multiple" in counts and size > 1)
            if not any(map(allows_count, choices)):
                raise ValueError("查询条件存在冲突。")
        elif counts and "multiple" not in counts and all(len(g.names) > max(counts) for g in choices):
            raise ValueError("查询条件存在冲突。")
        if kind == "band" and (
                relation == "same" and all(len(g.names) > 1 for g in choices)
                or relation == "cross" and all(g.exclusive and len(g.names) == 1 for g in choices)):
            raise ValueError("查询条件存在冲突。")
    return SnapshotCast(tuple(dict.fromkeys(groups)), tuple(dict.fromkeys(counts)), relation)


def _matches_cast(card, cast):
    characters = {normalize(character_identity(n)) for n in card.characters if n}
    ids = card.catalog.get("character_ids")
    count = len(set(ids)) if ids else len(characters)
    source_bands = card.catalog.get("bands", ())
    bands = {normalize(n) for n in source_bands if n and n != "未知乐队"}
    if count and cast.counts and count not in cast.counts and not ("multiple" in cast.counts and count > 1):
        return False
    if count == 1 and cast.bands:
        return False
    if card.catalog.get("character_links_complete") is False or not count:
        return None
    complete = bool(bands) and all(n and n != "未知乐队" for n in source_bands)
    if cast.bands and complete and (cast.bands == "same") != (len(bands) == 1):
        return False
    unknown = bool(cast.bands and not complete)
    for kind, actual in (("character", characters), ("band", bands)):
        groups = [group for group in cast.groups if group.kind == kind]
        if not groups:
            continue
        if not actual or (kind == "band" and not complete):
            unknown = True
        elif not any(g.names == actual if g.exclusive else g.names <= actual for g in groups):
            return False
    return None if unknown else True


def _snap_category_unions(parts):
    categories = {}
    for i in range(1, len(parts) - 1):
        if parts[i][0] != "separator" or parts[i-1][0] != "value" or parts[i+1][0] != "value":
            continue
        left, right = parts[i-1][1].casefold(), parts[i+1][1].casefold()
        if left in _SNAP_LIVE_ALIASES and right in _SNAP_LIVE_ALIASES:
            categories[i-1] = "live", _SNAP_LIVE_ALIASES[left]
            categories[i+1] = "live", _SNAP_LIVE_ALIASES[right]
        elif "扩判" in (left, right) and {left, right} <= {"扩判", "just", "combo", "luck"}:
            categories[i-1] = "gekisou", _JUST_WINDOW if left == "扩判" else left.upper()
            categories[i+1] = "gekisou", _JUST_WINDOW if right == "扩判" else right.upper()
    return categories


def _direct_values(parts):
    field = None
    pending = separated = seen = False
    for i, (kind, value) in enumerate(parts):
        word = value.casefold()
        skill_id = _SKILL_ID.fullmatch(word) if kind == "value" else None
        if skill_id and not pending:
            field = skill_id[1] + "id"
            number = skill_id[2]
            if number:
                yield i, field, number
                pending = separated = False
                seen = True
                continue
            kind = "field"
            word = field
        if kind == "field" or kind == "value" and not pending and not separated and word in _BARE_FIELDS:
            if pending or separated:
                raise ValueError(f"{field or '筛选条件'}缺少筛选值。")
            field, pending = word, True
            continue
        if kind == "separator":
            if pending or separated or not seen:
                raise ValueError("分隔符两侧都需要筛选值。")
            separated = True
            continue
        if not pending and not separated:
            field = None
        if kind == "quoted":
            if field is None:
                field = "卡名"
            if _DIRECT_FIELDS.get(field) not in {"title", "activity", "gacha"}:
                raise ValueError(f"无法识别“{field}”的筛选值“{value}”。")
        if not value.strip():
            raise ValueError(f"{field or '筛选条件'}缺少筛选值。")
        yield i, field, value
        pending = separated = False
        seen = True
    if pending or separated:
        raise ValueError(f"{field if pending else '分隔符后'}缺少筛选值。")


class MissingRelation(ValueError):
    """The selected regional publication lacks the requested information catalog."""


def _parse_direct_filters(query, repository, *, support):
    filters = {}
    groups, counts, band_conditions = [], [], set()
    terms, skills = [], []
    cards = repository.support_cards if support else repository.cards
    titles = {c.id: {normalize(t) for t in _card_titles(c) if t} for c in cards}
    related = {} if support else related_titles(repository.capture_catalog())
    parts = list(_card_parts(query, repository, titles, related, support=support))
    categories = _snap_category_unions(parts) if support else {}

    def add(dimension, value):
        filters.setdefault(dimension, []).append(value)

    for index, field, value in _direct_values(parts):
        key = _DIRECT_FIELDS.get(field)
        if key in {"title", "activity", "gacha"}:
            if key != "title":
                if support:
                    raise ValueError(f"留影卡不支持“{field}”筛选。")
                if key not in related:
                    raise MissingRelation(f"当前区服的{field}资料暂不可用。")
            terms.append((key, value))
            continue
        if field in _CHARACTER_ID_FIELDS or re.fullmatch(r"(?:角色(?:id|编号)|characterid)\d*", value, re.I):
            raise ValueError("不再支持角色编号，请用角色名查询。")
        if field == "星级" or _MEMBER_RARITY.fullmatch(value) or (key == "rarity" and value.isdecimal()):
            raise ValueError(f"不支持星级“{value}”，请用 R、SR、SSR 或 {'EX' if support else 'BD'}。")
        if field is None and _PAGE.search(value) and not any(normalize(value) in row for row in titles.values()):
            raise ValueError("不支持页码，请直接输入查卡条件。")
        if field is None and re.fullmatch(r"[+-]\d+", value):
            raise ValueError(f"无法识别“{value}”，激奏数值请带上类型。")
        if key == "id" or field is None and _CARD_ID.fullmatch(value):
            ident = _CARD_ID.fullmatch(value)
            if not ident:
                raise ValueError(f"请提供完整卡牌 ID，无法识别“{value}”。")
            add("title_ids", int(ident[1]))
            continue
        if field is None and (value.startswith("#") or re.match(r"id[+-]?\d", value, re.I) or value.isdecimal()):
            raise ValueError(f"请提供完整卡牌 ID，无法识别“{value}”。")
        if value in _UNRESTRICTED and (field is None or key in _FIELDS.values()):
            continue
        if (field is None or key) and (kinds := _acquisition_values(value, key)):
            filters.setdefault("acquisition", []).extend(kinds)
            continue
        if key == "rarity" and value.upper() not in RARITIES:
            raise ValueError(f"无法识别稀有度“{value}”，请用 R、SR、SSR 或 {'EX' if support else 'BD'}。")
        if key == "rarity" or field is None and value.upper() in RARITIES:
            add(*_card_filter(value, "rarity", repository, support=support))
            continue
        if key == "type" or field is None and attribute_id(value) is not None:
            add(*_card_filter(value, "type", repository, support=support))
            continue
        if support and field is None:
            if value in _CAST_COUNT:
                counts.append(_CAST_COUNT[value])
                continue
            if value in _CAST_BANDS:
                band_conditions.add(_CAST_BANDS[value])
                continue
            if re.fullmatch(r"[\d零六七八九十]+人", value):
                raise ValueError(f"无法识别出镜人数“{value}”，可用 1人 至 5人 或 多人。")
        if index in categories and (not field or key == categories[index][0]):
            add(*categories[index])
            continue
        if key in {None, "live", "gekisou", "leader"}:
            skill = parse_skill_term(value, support=support, field=field)
            if skill is not None:
                skills.append(skill)
                continue
        if field and key is None:
            raise ValueError(f"无法识别筛选条件“{field}={value}”。")
        if key == "leader" and support:
            raise ValueError("留影卡没有队长技能。")
        if key in (None, "live"):
            category = (_SNAP_LIVE_ALIASES if support else _LIVE_SHORT).get(value.casefold())
            if category:
                add("live", category)
                continue
        if support and key in (None, "character", "band") and (
                "+" in value or re.match(r"(?:仅|纯|all).+", value, re.I)):
            try:
                groups.extend(_cast_groups(value, repository, key))
            except UnknownCardEntity:
                needle = normalize(value)
                if key or not any(needle in name for row in titles.values() for name in row):
                    raise
                terms.append(("title", value))
            continue
        if key:
            add(*_card_filter(value, key, repository, support=support))
            continue
        try:
            add(*_entity(value, None, repository))
        except UnknownCardEntity:
            kind = "support_card" if support else "card"
            alias = resolve_exact_alias(kind, value, repository)
            if alias.entity and alias.entity.kind == kind:
                add("title_ids", alias.entity.value)
                continue
            if looks_like_skill(value) and not any(normalize(value) in name for row in titles.values() for name in row):
                raise ValueError(f"无法识别技能条件“{value}”。") from None
            terms.append((None, value))
    validate_skill_terms(skills)
    cast = _snapshot_cast(filters, groups, counts, band_conditions)
    ids, suggestions = title_matches(terms, titles, related) if terms else (None, ())
    return CardRequest(support=support, query=query, direct=True, cast=cast,
                       filters=CardFilters(**{key: tuple(dict.fromkeys(values)) for key, values in filters.items()}),
                       matched_title_ids=ids, suggested_title_ids=suggestions,
                       skill_terms=tuple(dict.fromkeys(skills)))


def parse_card_request(query, repository, *, support=False, art=False, direct_command=False):
    from ..commands import _split_page
    query = unicodedata.normalize("NFKC", query).strip()
    if len(query) > 512:
        raise ValueError("筛选条件过长，请精简到512字以内。")
    if art or direct_command:
        if ident := _CARD_ID.fullmatch(query):
            return CardRequest(support, "art" if art else "detail", int(ident[1]), query=query, direct=True)
        if art:
            command = "/查留影卡面" if support else "/查卡面"
            raise ValueError(f"请指定一张卡的完整 ID，例如 {command} 65。")
        if not query:
            raise ValueError("/查留影卡 65 查详情，/查留影卡 灯+爱音 查同框，/查留影卡 id 看技能表。" if support else
                             "/查卡 65 查详情，/查卡 MyGO SSR 150% 筛选，/查卡 id 看技能表。")
        return _parse_direct_filters(query, repository, support=support)
    query, page = _split_page(query)
    if page < 1:
        raise ValueError("页码必须从1开始。")
    ident = re.fullmatch(r"(?:ID\s*[:=]?\s*)?(\d+)", query, re.I)
    if ident:
        return CardRequest(support, "detail", int(ident[1]), page, query)
    filters = {}
    explicit_id = None
    def add(key, value):
        filters.setdefault(key, []).append(value)
    fields = list(re.finditer(r"([^\s=：:]+)\s*[=：:]\s*", query))
    bare = query[:fields[0].start()].strip() if fields else query
    # Preserve catalog names containing spaces when combined with bare rarity aliases.
    names = {n for c in (*repository.cards, *repository.support_cards)
             for n in (c.title, c.character, getattr(c, "band", ""),
                       *(v for group in c.localized.values() for v in group.values())) if " " in n}
    chunks, remaining = [], bare
    while remaining:
        matched = next((n for n in sorted(names, key=len, reverse=True)
                        if re.match(re.escape(n) + r"(?=\s|$)", remaining, re.I)), None)
        if matched:
            chunks.append((None, remaining[:len(matched)]))
            remaining = remaining[len(matched):].strip()
        else:
            parts = remaining.split(None, 1)
            chunks.append((None, parts[0]))
            remaining = parts[1] if len(parts) > 1 else ""
    if bare:
        try:
            _entity(bare, None, repository)
            chunks = [(None, bare)]
        except ValueError:
            source = repository.support_cards if support else repository.cards
            if any(normalize(bare) in {normalize(c.title), *(normalize(n) for n in c.localized.get("title", {}).values())} for c in source):
                chunks = [(None, bare)]
    for i, match in enumerate(fields):
        key = _FIELDS.get(match[1].lower())
        if not key:
            raise ValueError(f"未知筛选维度“{match[1]}”；可用：稀有度、颜色、获取分类、乐队、角色、LIVE、击奏、得意。")
        value = query[match.end():fields[i + 1].start() if i + 1 < len(fields) else len(query)].strip()
        if not value:
            raise ValueError(f"{match[1]}缺少筛选值。")
        chunks.append((key, value))
    for key, values in chunks:
        for value in re.split(r"[,，、|/]|或", values):
            value = value.strip()
            if value in _UNRESTRICTED:
                continue
            if kinds := _acquisition_values(value, key):
                filters.setdefault("acquisition", []).extend(kinds)
                continue
            dimension = key or _legacy_bare_filter(value)
            if dimension is not None:
                add(*_card_filter(value, dimension, repository, support=support))
                continue
            if value.isdecimal():
                if explicit_id is not None:
                    raise ValueError("详情查询只能指定一个卡牌ID。")
                explicit_id = int(value)
                add("title_ids", explicit_id)
                continue
            try:
                add(*_entity(value, None, repository))
            except ValueError:
                exact = _exact_card_ids(value, repository, support=support)
                if not exact:
                    raise
                for card_id in exact:
                    add("title_ids", card_id)
    return CardRequest(support, mode="detail" if explicit_id is not None else "list", page=page,
                       query=query, filters=CardFilters(**{k: tuple(dict.fromkeys(v)) for k, v in filters.items()}))


def _matching_score_bands(bands, req):
    return tuple(dict.fromkeys(
        band["value"] for band in bands
        if (not req.live_conditions or band["condition"] in req.live_conditions)
        and (not req.live_score_ranges or any(
            (low is None or low <= band["value"]) and (high is None or band["value"] <= high)
            for low, high in req.live_score_ranges
        ))
    ))


def execute_card_request(req, repository, *, days=None):
    catalog = repository.capture_catalog()
    cache_state = catalog.cache_state
    if req.filters.character_ids:
        if catalog.metadata.get('info_catalog_available', {}).get('characters') is not True:
            return CardAnswer(req, error="角色 ID 目录暂不可用，请等待资料同步。", status="data_unavailable",
                              cache_state=cache_state)
        unknown_ids = set(req.filters.character_ids) - {person.id for person in catalog.characters}
        if unknown_ids:
            ids = "、".join(str(ident) for ident in sorted(unknown_ids))
            return CardAnswer(req, error=f"未找到角色 ID {ids}。", status="unknown_entity", cache_state=cache_state)
    # A role ID must be checked against the card links from the same publication.
    # Other requests use the repository's current query view, including on cache hits.
    card_source = catalog if req.filters.character_ids else repository
    cards = card_source.support_cards if req.support else card_source.cards
    if days is not None:
        if req.card_id is not None and req.card_id not in days and any(c.id == req.card_id for c in cards):
            return CardAnswer(req, status="empty", error=f"没有符合日期条件的卡牌。{req.query}", cache_state=cache_state)
        cards = [c for c in cards if c.id in days]
    if req.card_id is not None:
        matches = [c for c in cards if c.id == req.card_id]
        if len(matches) > 1:
            return CardAnswer(req, error="卡牌 ID 映射冲突，请等待数据核对。", status="ambiguous", cache_state=cache_state)
        if not matches:
            return CardAnswer(req, error=f"未找到{'SNAP' if req.support else '角色卡'} ID {req.card_id}，没有改查其他对象。", status="unknown_entity", cache_state=cache_state)
        if req.mode == "art":
            return CardAnswer(req, (matches[0],), cache_state=cache_state)
        detail = repository.support_card_with_detail if req.support else repository.card_with_detail
        return CardAnswer(req, (detail(matches[0]),), cache_state=cache_state)
    suggested = set(req.suggested_title_ids)
    if req.matched_title_ids is not None:
        matching_ids = set(req.matched_title_ids) | suggested
        cards = [card for card in cards if card.id in matching_ids]
    if req.has_live_details and req.filters.live and "score" not in req.filters.live:
        return CardAnswer(req, cache_state=cache_state)
    selected, corrections = [], []
    missing = set()
    for card in {c.id: c for c in cards}.values():
        keep = True
        card_missing = set()
        for key, values in req.filters.conditions():
            if key == "live" and req.has_live_details:
                continue
            unknown = False
            if key == "rarity":
                match = card.rarity in values
            elif key == "type":
                match = card.card_type in values
            elif key == "acquisition":
                kind = card.catalog.get("acquisition")
                if not isinstance(kind, str) or kind not in _ACQUISITION_TYPES:
                    card_missing.add("获取分类")
                    unknown = True
                match = kind in values
            elif key == "title_ids":
                match = card.id in values
            elif key == "character":
                if card.catalog.get("character_links_complete") is False:
                    card_missing.add("角色关联")
                    unknown = True
                names = card.characters if isinstance(card, SupportCard) else (card.character,)
                match = bool({normalize(character_identity(n)) for n in names} & {normalize(character_identity(n)) for n in values})
            elif key == "character_ids":
                # Haneoka validates these source IDs independently of localized names.
                ids = card.catalog.get("character_ids")
                if not ids:
                    card_missing.add("角色 ID 关联")
                    unknown = True
                match = bool(ids and set(ids).intersection(values))
            elif key == "band":
                bands = card.catalog.get("bands", []) if isinstance(card, SupportCard) else [card.band]
                if not bands or "未知乐队" in bands or card.catalog.get("character_links_complete") is False:
                    card_missing.add("乐队关联")
                    unknown = True
                match = bool({normalize(n) for n in bands} & {normalize(n) for n in values})
            elif key == "tags":
                if "tags" not in card.catalog or card.catalog.get("tags_complete") is False:
                    card_missing.add("得意乐曲")
                    unknown = True
                match = set(values) <= set(card.catalog.get("tags", {}))
            elif key == "leader":
                leader_type = card.catalog.get("member_leader_type")
                if not isinstance(leader_type, str) or (leader_type and leader_type not in _LEADER_TYPES):
                    card_missing.add("队长技能分类")
                    unknown = True
                match = leader_type in values
            else:
                actual = card.catalog.get("categories", {}).get(key, [])
                if not actual or None in actual:
                    card_missing.add("LIVE/击奏分类")
                    unknown = True
                match = bool(set(actual) & set(values))
                if key == "gekisou" and _JUST_WINDOW in values and "JUST" in actual and not match:
                    expanded = card.catalog.get(_JUST_WINDOW)
                    match = expanded is True
                    if expanded is None:
                        card_missing.add("JUST 扩判效果")
                        unknown = True
            # Unknown is not a proven mismatch; evaluate every dimension before
            # deciding whether this card could still belong to the result.
            if not match and not unknown:
                keep = False
        if keep and req.cast:
            match = _matches_cast(card, req.cast)
            if match is None:
                card_missing.add("出镜角色与乐队")
            elif not match:
                keep = False
        if keep and req.skill_terms:
            match = match_skill_terms(card, req.skill_terms)
            if match is None:
                card_missing.add("队长技能分类" if all(t.scope == "leader" for t in req.skill_terms) else "技能资料")
            elif not match:
                keep = False
        if keep and req.has_live_details:
            bands = card.catalog.get("live_score_bands")
            if bands is None:
                card_missing.add("演出技能数值与条件")
            elif not _matching_score_bands(bands, req):
                keep = False
        if keep:
            if card.id in suggested:
                if not card_missing:
                    corrections.append(card)
            elif card_missing:
                missing.update(card_missing)
            else:
                selected.append(card)
    if "获取分类" in missing and repository.data_source == "yume":
        return CardAnswer(req, error="当前数据源 Project Yume 不提供获取分类，此筛选需要 Haneoka 卡表。",
                          status="data_unavailable", cache_state=cache_state)
    if missing == {"获取分类"}:
        return CardAnswer(req, error="当前卡表的获取分类资料不完整，请等待资料同步后重试。",
                          status="data_unavailable", cache_state=cache_state)
    if missing:
        return CardAnswer(req, error="卡牌索引不完整（" + "、".join(sorted(missing)) + "），不能保证完整筛选；请等待数据同步后重试，未将未知分类当作无技能。", status="data_unavailable", cache_state=cache_state)
    if not selected and corrections:
        lines = [f"未找到符合“{req.query}”的卡牌。你可能想查以下卡名："]
        lines.extend(f"{card.title} · {req.command} {card.id}" for card in corrections[:5])
        return CardAnswer(req, error="\n".join(lines), status="ambiguous", cache_state=cache_state)
    if req.direct and len(selected) == 1:
        req = replace(req, mode="detail")
    if req.mode == "detail" and selected:
        detail = repository.support_card_with_detail if req.support else repository.card_with_detail
        selected = [detail(selected[0])]
    selected.sort(key=lambda c: (-c.rarity, c.id))
    if days is not None:
        selected.sort(key=lambda c: days[c.id], reverse=True)
    return CardAnswer(req, tuple(selected), cache_state=cache_state)


def _decimal_skills(text):
    for word in _WORD.finditer(text):
        if "." in word[0] and parse_skill_term(word[0], support=True):
            yield word


def query_cards(query, repository, *, support=False, art=False, direct_command=False, date_region=None):
    try:
        records = repository.support_cards if support else repository.cards
        release = None
        if direct_command:
            release = release_query(query, records, date_region, id_pairs=not art,
                                    protect_numbers=_decimal_skills if support and not art else None)
        if not release:
            req = parse_card_request(query, repository, support=support, art=art, direct_command=direct_command)
            return execute_card_request(req, repository)
        resource = "support-cards" if support else "cards"
        days = release.matching(repository.capture_catalog(), resource, records)
        if release.text or art:
            req = parse_card_request(release.text, repository, support=support, art=art,
                                     direct_command=True)
        else:
            req = CardRequest(support=support, direct=True)
        req = replace(req, query=release.description)
        answer = execute_card_request(req, repository, days=days)
        return replace(answer, date_label=release.label, release_days=days)
    except MissingRelation as exc:
        return CardAnswer(CardRequest(support, query=query), error=str(exc), status="data_unavailable")
    except ValueError as exc:
        return CardAnswer(CardRequest(support, query=query), error=str(exc),
                          status="ambiguous" if isinstance(exc, CharacterAmbiguity) else "invalid_arguments")


def card_source(card):
    if card.catalog.get("source") != "haneoka":
        return "Project Yume"
    return "Haneoka"


def detail_text(card, locale="zh"):
    support = isinstance(card, SupportCard)
    live, gek = labels(card)
    bands = card.catalog.get("bands", []) if support else [localized_text(card, "band", locale)]
    lines = [f"{'留影卡详情' if support else '成员卡详情'} · ID {card.id}",
             localized_text(card, "title", locale), localized_text(card, "character", locale),
             "乐队：" + (" / ".join(bands) or "关联未获取"),
             f"{rarity_name(card)} · {TYPES.get(card.card_type, f'未知类型({card.card_type})')}",
             f"LIVE{'支援' if support else '技能'}：{live} · 击奏{'支援' if support else '技能'}：{gek}"]
    stats = tuple(v / 100 if support else v for v in (card.performance, card.technic, card.visual))
    state = "满级基础值"
    if card.catalog.get("source") == "haneoka" or any(stats):
        unit = "%" if support else ""
        lines.append(f"资料展示状态：{state}（非玩家培养状态）")
        lines.append(" / ".join(f"{name} {value:g}{unit}" for name, value in zip(("表演", "技巧", "形象"), stats)))
    else:
        lines.append("数值状态未核实，暂不展示培养数值。")
    if not support:
        tags = card.catalog.get("tags")
        lines.append("得意乐曲：" + ("映射未确认" if card.catalog.get("tags_complete") is False else
                                    " / ".join(n.get(locale) or n.get("ja") or k for k, n in tags.items()) if tags else "标签未获取"))
    names = {"leaderSkill": "队长技能", "liveSkill": "LIVE技能", "gekisouSkill": "击奏技能",
             "supportSkill": "LIVE支援", "gekisouSupportSkill": "击奏支援"}
    ids = skill_ids(card)
    for index, skill in enumerate(card.skills):
        lang = card.catalog.get("skill_languages", {}).get(skill.kind, "未知")
        ident = f" ID {ids[index]}" if ids[index] is not None else ""
        lines += [f"{names.get(skill.kind, skill.kind)}{ident} · {localized_text(skill, 'name', locale)}",
                  "效果（Lv.5；来源语言 " + lang + "）：" + (localized_text(skill, "description", locale) or "详情未获取")]
        levels = card.catalog.get("skill_levels", [])
        if index < len(levels):
            lines.extend(f"Lv.{i + 1} " + (d.get(locale) or d.get("ja") or "未知")
                         for i, d in enumerate(levels[index]))
    for relation in card.catalog.get("relations", []):
        lines.append(relation["kind"] + " ID " + str(relation["id"]) + " " +
                     (relation["name"].get(locale) or relation["name"].get("ja") or "未知"))
    if not card.skills:
        lines.append("技能详情暂不可用；不代表无技能。")
    lines.append("资料与完整卡面：" + card_source(card))
    if card.catalog.get("detail_stale"):
        lines.append("详情使用上次有效缓存。")
    return "\n".join(lines)


def catalog_notice(cards):
    """Status retained by every complete-list image and text fallback."""
    notices = []
    if any(c.catalog.get("detail_stale") for c in cards):
        notices.append("部分详情使用上次有效缓存。")
    if any(not c.catalog.get("detail_loaded") for c in cards):
        notices.append("部分技能资料未获取，未知分类不会当作无技能。")
    return "\n" + "\n".join(notices) if notices else ""
