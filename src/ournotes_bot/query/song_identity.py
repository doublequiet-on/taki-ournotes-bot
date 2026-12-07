# L3
# Input: 歌曲目录、名称、ID 或已核实别名。
# Output: 精确实体、直接查曲的字面匹配或待确认候选，以及消歧指令。
# Pos: Query / Deterministic；见 L2-2.md。
# Effects/Dependencies: 读取本地别名；无联网、绘图或平台依赖。
"""Entity-first song resolution, shared by unique-object and list queries."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from unicodedata import name as character_name

from ..data import SongNames, localized_text, normalize
from ..i18n import tr
from .entity_lexicon import scoped_song_matches, resolve_exact_alias, song_alias_targets


class QueryProblem(str):
    """String-compatible parse diagnostic with a machine-readable terminal code."""
    def __new__(cls, message, status="invalid_arguments"):
        instance = super().__new__(cls, message)
        instance.status = status
        return instance


def exact_songs(repository, term: str):
    needle = normalize(term)
    index = getattr(repository, "song_name_index", None)
    if index is not None:
        direct = index.exact.get(needle)
        if direct:
            return direct
        if not needle or resolve_exact_alias("song", term, repository).ambiguous:
            return ()
        targets = song_alias_targets(needle)
        ids = {song.id for target in targets for song in index.exact.get(target, ())}
        return tuple(row.song for row in index.rows if row.song.id in ids) if ids else ()

    songs = tuple(repository.songs)
    catalog = tuple((str(s.id), (s.title, *s.titles, *s.localized.get("title", {}).values()))
                    for s in songs)
    direct = tuple(s for s in songs if needle == str(s.id) or needle in {
        normalize(t) for t in (s.title, *s.titles, *s.localized.get("title", {}).values())})
    if direct:
        return direct
    if resolve_exact_alias("song", term, repository).ambiguous:
        return ()
    ids = set(scoped_song_matches(term, catalog))
    return tuple(s for s in songs if str(s.id) in ids)


SONG_SUGGESTION_LIMIT = 10
SHORT_SONG_SUGGESTION_LIMIT = 3


def direct_song_names(repository, term: str):
    """Return song records and their suggestion limit, or zero for literal matches."""
    index = getattr(repository, "song_name_index", None)
    if not term:
        return tuple({song.id: song for song in repository.songs}.values()), 0
    exact = exact_songs(repository, term)
    if exact:
        return tuple({song.id: song for song in exact}.values()), 0
    needle = normalize(term)
    if not needle or needle.isdecimal():
        return (), 0

    alias = resolve_exact_alias("song", term, repository)
    if alias.ambiguous:
        return (), 0
    rows = (index.rows if index is not None else
            tuple(map(SongNames.from_song, {song.id: song for song in repository.songs}.values())))
    if alias.entity and alias.entity.kind == "band":
        band = normalize(alias.entity.value)
        return tuple(row.song for row in rows if row.primary_band == band), 0

    exact_band = tuple(sorted((row.song for row in rows if needle in row.bands), key=lambda song: song.id))
    if exact_band:
        return exact_band, 0

    keywords = tuple(word for part in term.split() if (word := normalize(part)))
    confirmed = []
    unmatched = []
    for row in rows:
        song, titles = row.song, row.titles
        continuous = (*titles, *row.bands, row.phonetic)
        if needle in continuous:
            confirmed.append((0, song))
        elif any(needle in title for title in continuous):
            confirmed.append((1, song))
        elif len(keywords) > 1 and any(all(word in title for word in keywords) for title in titles):
            confirmed.append((2, song))
        else:
            unmatched.append((song, titles))

    if confirmed:
        confirmed.sort(key=lambda pair: (pair[0], pair[1].id))
        return tuple(song for _, song in confirmed), 0
    if is_three_han_title(needle):
        candidates = [song for song, titles in unmatched if any(
            is_three_han_title(title) and sum(a != b for a, b in zip(needle, title)) == 1
            for title in titles
        )]
        return tuple(sorted(candidates, key=lambda song: song.id)), SHORT_SONG_SUGGESTION_LIMIT
    if len(needle) < 4:
        return (), 0

    threshold = 0.75 if len(needle) == 4 else 0.72
    approximate = []
    for song, titles in unmatched:
        if (score := _similarity(needle, titles, threshold)) >= threshold:
            approximate.append((-score, song))
    approximate.sort(key=lambda pair: (pair[0], pair[1].id))
    return tuple(song for _, song in approximate), SONG_SUGGESTION_LIMIT


def _similarity(needle, titles, threshold):
    best = 0.0
    for title in titles:
        # The length and multiset checks bound SequenceMatcher.ratio() from above.
        if 2 * min(len(needle), len(title)) / (len(needle) + len(title)) < threshold:
            continue
        matcher = SequenceMatcher(None, needle, title)
        if matcher.quick_ratio() >= threshold:
            best = max(best, matcher.ratio())
    return best


def song_suggestions(songs, limit):
    """Keep the full short-title count so the reply can report ambiguity."""
    return tuple(songs if limit == SHORT_SONG_SUGGESTION_LIMIT else songs[:limit])


def song_suggestion_text(songs, locale, warning="", *, limit):
    if limit == SHORT_SONG_SUGGESTION_LIMIT and len(songs) > limit:
        text = tr(locale, "song_suggestions_broad", count=len(songs))
        return text + ("\n" + warning.strip() if warning else "")
    rows = [tr(locale, "song_suggestions")]
    rows.extend(f"{localized_text(song, 'title', locale)} · {localized_text(song, 'band', locale)} · ID {song.id}"
                for song in songs[:limit])
    if warning:
        rows.append(warning.strip())
    return "\n".join(rows)


def unique_candidates(repository, term: str):
    exact = exact_songs(repository, term)
    if exact:
        return exact
    if resolve_exact_alias("song", term, repository).ambiguous:
        return ()
    return tuple(repository.search(term, limit=len(repository.songs)))


def is_three_han_title(value: str) -> bool:
    """Check a normalized title for exactly three Han characters."""
    return len(value) == 3 and all(
        character == "〇" or character_name(character, "").startswith(
            ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-"))
        for character in value
    )


def chart_candidates(repository, term: str):
    """Use a single positional substitution for three-Han titles after literal lookup."""
    needle = normalize(term)
    if not is_three_han_title(needle):
        return unique_candidates(repository, term), False
    exact = exact_songs(repository, term)
    if exact:
        return exact, False
    if resolve_exact_alias("song", term, repository).ambiguous:
        return (), False

    literal = []
    typos = {}
    index = getattr(repository, "song_name_index", None)
    rows = index.rows if index is not None else (SongNames.from_song(song, include_bands=False)
                                                 for song in repository.songs)
    for row in rows:
        song, titles = row.song, row.titles
        if any(needle in title for title in titles):
            literal.append(song)
        elif any(is_three_han_title(title) and sum(a != b for a, b in zip(needle, title)) == 1
                 for title in titles):
            typos.setdefault(song.id, song)
    if literal:
        return tuple(sorted(literal, key=lambda song: song.id)), False
    return tuple(typos[song_id] for song_id in sorted(typos)), True


def candidate_text(songs, difficulty: str | None = None, *, mirror: bool = False,
                   coverage: tuple[float, ...] = (), short_typo: bool = False, locale: str = "zh") -> str:
    suffix = (f" {difficulty}" if difficulty else "") + (" 镜像" if mirror else "")
    if coverage:
        suffix += " " + "/".join(str(v).removesuffix(".0") if short_typo else str(v) for v in coverage)
    if short_typo:
        if len(songs) > SHORT_SONG_SUGGESTION_LIMIT:
            return tr(locale, "song_suggestions_broad", count=len(songs))
        rows = [tr(locale, "chart_short_suggestions")]
        for song in songs:
            title = localized_text(song, "title", locale)
            band = localized_text(song, "band", locale)
            rows.append(f"{title} · {band} · ID {song.id} → /查谱面 {song.id}{suffix}")
        return "\n".join(rows)
    rows = ["匹配到多首歌曲，请用 ID 选择：" if len(songs) > 1 else "未确认完整歌曲名称，请核对候选并用 ID 选择："]
    rows.extend(f"{s.title}（ID {s.id}）→ /查谱面 {s.id}{suffix}" for s in songs[:10])
    if len(songs) > 10:
        rows.append(f"共 {len(songs)} 个候选，请补充完整名称缩小范围。")
    return "\n".join(rows)


def literal_song_match(repository, term, song):
    """A unique substring may resolve; edit-distance suggestions need confirmation."""
    if song in exact_songs(repository, term):
        return True
    needle = normalize(term)
    names = (song.title, *song.titles, *song.localized.get("title", {}).values())
    return bool(needle and any(needle in normalize(name) for name in names))


def protect_entity(text, repository):
    """Protect the longest complete entity span before consuming condition tokens."""
    if repository is None:
        return text, ""
    words = list(re.finditer(r"\S+", text))
    for size in range(len(words), 0, -1):
        for start in range(len(words) - size + 1):
            left, right = words[start].start(), words[start + size - 1].end()
            value = text[left:right]
            if exact_songs(repository, value):
                return text[:left] + "TAKIENTITYTOKEN" + text[right:], value
    return text, ""
