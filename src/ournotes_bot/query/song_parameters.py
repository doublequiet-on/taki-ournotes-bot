# L3
# Input: NFKC 查询文本、当前可见歌曲目录。
# Output: SongFilter、各难度独立的整数区间或参数错误。
# Pos: Query / Deterministic，查曲与查谱面共享名称、ID 和难度语法。
# Effects: 仅查询当前目录及本地别名。
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata
from typing import NamedTuple

from ..data import normalize
from ..domain.attributes import ATTRIBUTE_NAMES, attribute_id
from .entity_lexicon import band_aliases, band_name_variants, resolve_exact_alias, song_alias_spellings
from ..domain.bounds import Bounds
from .number_filter import parse_bounds
from .song_identity import protect_entity
from .song_conditions import INTEGER_LEVEL_HINT

DIFFS = {term: full for full, names in (
    ("EASY", "EZ EASY 简单 簡單 イージー"),
    ("NORMAL", "NM NORMAL 普通 ノーマル"),
    ("HARD", "HD HARD 困难 困難 ハード"),
    ("EXPERT", "EX EXPERT 专家 專家 エキスパート"),
) for term in names.split()}
_DIFFICULTY = re.compile(r"(?:diff=)?(" + "|".join(sorted(DIFFS, key=len, reverse=True)) +
                         r"|ALL|全难度)(?=$|lv|[<>=≥≤大于小至少多\d])", re.I)
_CATEGORIES = {word: ident for ident, names in (
    (1, "原创 原创曲 原創 原創曲 original オリジナル"),
    (2, "虚拟 虚拟歌手 虛擬 虛擬歌手 virtual vocaloid v家 バーチャル"),
    (3, "jpop j-pop"), (4, "动画 動畫 动漫 動漫 anime アニメ"),
    (5, "游戏 遊戲 game ゲーム"), (7, "其他 其它 other その他"),
) for word in names.split()}
_COVERS = {2, 3, 4, 5, 7}
_MISSION = {"J": "JUST", "C": "COMBO", "L": "LUCK", "?": "?"}
_ID = re.compile(r"(?:id[=:]?|#)?([1-9]\d{5,14})", re.I)
_ID_FIELDS = re.compile(r"(?<![^\s,、/])(?:id(?:\s*[=:])?|#)\s*(?=\d)", re.I)


def normalize_ids(text):
    return _ID_FIELDS.sub("#", unicodedata.normalize("NFKC", text))


def song_ids(text: str) -> tuple[int, ...]:
    """IDs are complete, standalone arguments. A level or a duration is never an ID."""
    tokens = re.split(r"[\s,、/]+", text)
    ids = []
    for token in tokens:
        if match := _ID.fullmatch(token):
            ids.append(int(match[1]))
        elif re.match(r"(?:#(?:\d|$)|id(?:[=:]|\d|$))", token, re.I):
            raise ValueError("请输入完整歌曲 ID，例如 100001。")
    return tuple(dict.fromkeys(ids))


class LevelCondition(NamedTuple):
    difficulties: tuple[str, ...]
    bounds: Bounds | None


@dataclass(frozen=True)
class SongFilter:
    term: str = ""
    colors: tuple[int, ...] = ()
    mode: str = ""
    missions: tuple[str, ...] = ()
    bands: tuple[str, ...] = ()
    categories: tuple[int, ...] = ()
    levels: tuple[LevelCondition, ...] = ()
    ids: tuple[int, ...] = ()

    @property
    def query(self):
        return serialize_filter(self)

    @property
    def difficulty(self):
        names = self.levels[0].difficulties if len(self.levels) == 1 else ()
        return names[0] if len(names) == 1 else ""

    @property
    def single_range(self):
        return self.levels[0].bounds if len(self.levels) == 1 else None

    @property
    def level(self):
        bound = self.single_range
        return (bound.low or bound.high) if bound else None

    @property
    def comparison(self):
        return self.single_range.operator if self.single_range else ""

    @property
    def integer_level(self):
        return self.level is not None


def serialize_filter(request):
    if request.ids:
        return " ".join(map(str, request.ids))
    parts = [request.term] if request.term else []
    if request.bands:
        parts.append("乐队=" + "/".join(request.bands))
    if request.colors:
        parts.append("颜色=" + "/".join(ATTRIBUTE_NAMES[c] for c in request.colors))
    if request.categories:
        labels = {1: "原创", 2: "虚拟", 3: "J-POP", 4: "动画", 5: "游戏", 7: "其他"}
        parts.append("翻唱" if set(request.categories) == _COVERS else "/".join(labels[k] for k in request.categories))
    if request.mode:
        prefix = {"pure": "纯", "all": "包含全部"}.get(request.mode, "")
        value = "混合" if request.mode == "mixed" else prefix + "/".join(request.missions)
        parts.append("激奏=" + value)
    for difficulties, bounds in request.levels:
        if difficulties:
            parts.append("/".join(difficulties))
        if bounds:
            parts.append("lv" + bounds.label())
    return " ".join(parts)


def band_names(repository):
    names = {}
    for song in getattr(repository, "songs", ()):
        for name in (song.band, *song.localized.get("band", {}).values()):
            if name:
                names[normalize(name)] = song.band
    song_aliases = {normalize(value) for value in song_alias_spellings()} if repository is not None else set()
    for alias, target in band_aliases():
        if normalize(alias) in song_aliases and resolve_exact_alias("song", alias, repository).ambiguous:
            continue
        for spelling in band_name_variants(target):
            if spelling in names:
                names[normalize(alias)] = names[spelling]
                break
    return names


def normalize_band_words(text, names):
    for band in sorted(set(names.values()), key=len, reverse=True):
        if " " in band:
            text = re.sub(r"(?<![^\s=:/,])" + re.escape(band) + r"(?=[\s/,]|$)", lambda _: normalize(band), text, flags=re.I)
    return text


def _mission(value):
    value = value.upper()
    if value == "混合":
        return "mixed", ()
    pure, all_types = value.startswith("纯"), value.startswith("包含全部")
    value = re.sub(r"^(?:纯|包含全部|包含)", "", value)
    if re.fullmatch(r"[JCL?]{1,3}", value):
        missions = tuple(_MISSION[c] for c in value)
    else:
        missions = tuple(_MISSION.get(v, v) for v in re.split(r"[/,+]", value))
    if (not 1 <= len(missions) <= 3 or any(v not in _MISSION.values() for v in missions)
            or pure and len(missions) != 1 or "?" in missions and (len(missions) != 3 or all_types or set(missions) == {"?"})):
        return None
    mode = ("pure" if pure else "all" if all_types or len(missions) == 2 else
            "exact" if len(missions) == 3 else "contains")
    return mode, missions


_DECIMAL_LEVEL = re.compile(r"(?<!\S)(?:等级|至少|至多|大于|小于)?\d{1,2}\.\d+(?:及?以[上下]|\+)?(?!\S)")


def decimal_levels(text):
    """Keep standalone decimals in the level parser unless marked as a date."""
    for match in _DECIMAL_LEVEL.finditer(text):
        if not re.search(r"(?:日期|时间|時間)\s*[=:]\s*$", text[:match.start()]):
            yield match


def _level(word):
    value = re.sub(r"^lv\.?", "", word, flags=re.I).replace("级", "")
    if _DECIMAL_LEVEL.fullmatch(word):
        raise ValueError(INTEGER_LEVEL_HINT)
    bounds = parse_bounds(value)
    if bounds:
        if "." in value:
            raise ValueError(INTEGER_LEVEL_HINT)
        if any(v is not None and not 1 <= v <= 40 for v in (bounds.low, bounds.high)):
            raise ValueError("等级须在 1～40 之间。")
    elif re.fullmatch(r"(?=.*\d)(?:大于|小于|至少|至多|[<>=≥≤]+)?[+\-.\d~〜到至]+(?:以上|以下)?", value):
        raise ValueError("等级须为 1～40 之间的整数。")
    return bounds


def _level_conditions(clauses):
    names = tuple(dict.fromkeys(diff for diffs, _ in clauses for diff in diffs))
    free = [value for diffs, value in clauses if not diffs]
    shared = len(free) <= 1 or (len(names) <= 1 and len(set(free)) == 1)
    if shared and not any(diffs and value for diffs, value in clauses):
        return (LevelCondition(names, free[0] if free else None),) if clauses else ()
    grouped = {}
    i = 0
    while i < len(clauses):
        diffs, bounds = clauses[i]
        if not diffs or bounds is None:
            if i + 1 < len(clauses):
                following, next_bounds = clauses[i + 1]
                if bool(diffs) != bool(following) and bool(bounds) != bool(next_bounds):
                    diffs, bounds = diffs or following, bounds or next_bounds
                    i += 1
        if not diffs or bounds and grouped.get(diffs) not in (None, bounds):
            raise ValueError("查询条件存在冲突，每档难度请指定一个等级条件。")
        grouped[diffs] = bounds or grouped.get(diffs)
        i += 1
    return tuple(LevelCondition(diffs, bound) for diffs, bound in grouped.items())


def parse_song_parameters(text, repository, *, direct):
    text, protected = protect_entity(text, repository)
    names = band_names(repository)
    text = normalize_band_words(text, names)
    text = re.sub(r"\s*([=:/,、])\s*", r"\1", text).replace("、", ",")
    text = re.sub(r"(?<!\S)(颜色|属性|乐队|band|激奏|击奏)\s+", r"\1=", text, flags=re.I)
    text = re.sub(r"(?<!\S)(?:lv\.?|大于|小于|>=|<=|>|<)\s+(?=\d)", lambda m: m[0].strip(), text, flags=re.I)
    colors, categories, bands = set(), set(), []
    covers = False
    clauses = []
    mode, missions = "", ()
    words = [protected] if protected else []
    for word in text.split():
        field = re.match(r"^(颜色|属性|乐队|band|激奏|击奏)[=:]?", word, re.I)
        key = field[1].lower() if field else ""
        value = word[field.end():] if field else word
        pieces = re.split(r"[,/或]", value)
        if key in ("颜色", "属性") or not key and any(attribute_id(v) for v in pieces):
            for part in pieces:
                color = attribute_id(part)
                if not color:
                    raise ValueError(f"未知歌曲属性「{part}」。")
                colors.add(color)
            continue
        if key in ("乐队", "band") or (direct and not key and any(normalize(p) in names for p in pieces)):
            for part in pieces:
                if normalize(part) not in names:
                    raise ValueError(f"无法识别乐队「{part}」。")
                bands.append(names[normalize(part)])
            continue
        if not key and all(p.lower() in _CATEGORIES or p.lower() in ("翻唱", "翻唱曲", "cover") for p in pieces):
            for part in pieces:
                category = _CATEGORIES.get(part.lower())
                if category:
                    categories.add(category)
                else:
                    covers = True
            continue
        if key and value.startswith(("激奏", "击奏")):
            raise ValueError("查询条件存在冲突，请只给出一个激奏条件。")
        mission = _mission(value) if direct or key or value.startswith("纯") else None
        if key or mission:
            if not value:
                raise ValueError("请指定激奏条件的值。")
            if not mission:
                raise ValueError(f"激奏条件无法识别「{value}」。")
            if mode and mission != (mode, missions):
                raise ValueError("查询条件存在冲突，请只给出一个激奏条件。")
            mode, missions = mission
            continue
        if len(pieces) > 1 and all(p.upper() in DIFFS for p in pieces):
            clauses.append((tuple(dict.fromkeys(DIFFS[p.upper()] for p in pieces)), None))
            continue
        diff = _DIFFICULTY.match(word)
        if diff:
            name = DIFFS.get(diff[1].upper(), "ALL")
            remaining = word[diff.end():]
            bound = _level(remaining) if remaining else None
            if remaining and not bound:
                raise ValueError(f"无法识别等级「{remaining}」。")
            clauses.append(((name,), bound))
        elif bound := _level(word):
            clauses.append(((), bound))
        elif re.search(r"[=:<>]|\blv\b|^(?:黑|白|橙|青|灰)色$|^(?:page|页)\d*$", word, re.I):
            raise ValueError(f"无法识别歌曲条件「{word}」。")
        else:
            words.append(word)
    if covers and not categories.intersection(_COVERS):
        categories.update(_COVERS)
    words = list(dict.fromkeys(words))
    if protected and len(words) > 1:
        extra = " ".join(words[1:])
        raise ValueError(f"无法识别歌曲条件「{extra}」。已识别歌名「{protected}」。")
    levels = _level_conditions(clauses)
    if direct and not (words or colors or mode or bands or categories):
        if not any(value or names != ("ALL",) for names, value in levels):
            raise ValueError("请指定歌名、完整歌曲 ID 或筛选条件。")
    return SongFilter(term=" ".join(words), colors=tuple(sorted(colors)), mode=mode, missions=missions,
                      bands=tuple(dict.fromkeys(bands)), categories=tuple(sorted(categories)),
                      levels=levels)
