# L3
# Input: 来源记录／详情、主缓存、数据基址与缓存路径、独立主资料／谱面来源配置、加载／刷新请求及名称检索词。
# Output: Song／Chart／Card／SupportCard／Skill、名称规则、SongRepository 聚合记录与缓存／完整度状态、CatalogView 一致捕获。
# Pos: Data / Catalog 的领域记录、主资料聚合、详情与主缓存实现；见 L2-2-Catalog.md。
# Effects/Dependencies: 调用 Sources；Yume 保留兼容缓存与详情回退，Haneoka 使用独立完整快照且不跨源补全；Haneoka 刷新串行、IO 不持发布锁；frozen 记录含 dict。

from __future__ import annotations

from copy import copy, deepcopy
import json
import re
import time
from threading import RLock
import unicodedata
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .sources.haneoka.song_traits import SongTraits, SongTraitsRepository
from .domain.query_policy import CURRENT_POLICY
from .domain.info_catalog import ActivityInfo, CharacterInfo, GachaInfo


@dataclass(frozen=True)
class Chart:
    difficulty: str
    level: int
    display_level: float
    notes: int | None
    chart_file: str


def note_text(notes: int | None) -> str:
    return f"{notes} Notes" if notes is not None else "Note：暂无资料"


def known_notes(value: object) -> int | None:
    """Only the source can establish a real zero; missing data is not zero."""
    return value if type(value) is int and value >= 0 else None


@dataclass(frozen=True)
class Song:
    id: int
    title: str
    titles: tuple[str, ...]
    band: str
    composer: str
    lyricist: str
    arranger: str
    start_at: str
    jacket_url: str
    charts: tuple[Chart, ...]
    localized: dict[str, dict[str, str]] = field(default_factory=dict)
    traits: SongTraits | None = None
    catalog: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Skill:
    kind: str
    name: str
    description: str
    localized: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Card:
    id: int
    asset_id: int
    title: str
    character: str
    band: str
    rarity: int
    card_type: int
    performance: int
    technic: int
    visual: int
    start_at: str
    skill_name: str
    full_url: str
    thumbnail_url: str
    localized: dict[str, dict[str, str]] = field(default_factory=dict)
    skills: tuple[Skill, ...] = ()
    catalog: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SupportCard:
    id: int
    title: str
    character: str
    characters: tuple[str, ...]
    rarity: int
    card_type: int
    performance: int
    technic: int
    visual: int
    start_at: str
    full_url: str
    thumbnail_url: str
    localized: dict[str, dict[str, str]] = field(default_factory=dict)
    skills: tuple[Skill, ...] = ()
    catalog: dict[str, Any] = field(default_factory=dict)


class DataError(RuntimeError):
    pass


_QUERY_TRANSLATION = str.maketrans({
    "灯": "燈",
    "爱": "愛",
    # Match hiragana and katakana spellings of the same title.
    **{chr(code): chr(code - 0x60) for code in range(ord("ァ"), ord("ヶ") + 1)},
    **dict.fromkeys("-_·・!！?？'\"“”‘’"),
})


def normalize(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).casefold()
    return "".join(folded.translate(_QUERY_TRANSLATION).split())


def localized_text(item: Song | Card | SupportCard | Skill, field_name: str, locale: str = "zh") -> str:
    original = str(getattr(item, field_name))
    return item.localized.get(field_name, {}).get(locale) or original


_ROMAJI = {
    "kya": "きゃ", "kyu": "きゅ", "kyo": "きょ", "sha": "しゃ", "shu": "しゅ", "sho": "しょ",
    "cha": "ちゃ", "chu": "ちゅ", "cho": "ちょ", "nya": "にゃ", "nyu": "にゅ", "nyo": "にょ",
    "hya": "ひゃ", "hyu": "ひゅ", "hyo": "ひょ", "mya": "みゃ", "myu": "みゅ", "myo": "みょ",
    "rya": "りゃ", "ryu": "りゅ", "ryo": "りょ", "gya": "ぎゃ", "gyu": "ぎゅ", "gyo": "ぎょ",
    "ja": "じゃ", "ju": "じゅ", "jo": "じょ", "bya": "びゃ", "byu": "びゅ", "byo": "びょ",
    "pya": "ぴゃ", "pyu": "ぴゅ", "pyo": "ぴょ", "shi": "し", "chi": "ち", "tsu": "つ", "fu": "ふ",
    "ya": "や", "yu": "ゆ", "yo": "よ", "wa": "わ", "wo": "を",
    "a": "あ", "i": "い", "u": "う", "e": "え", "o": "お",
}
for _consonant, _kana in {
    "k": "かきくけこ", "s": "さしすせそ", "t": "たちつてと", "n": "なにぬねの",
    "h": "はひふへほ", "m": "まみむめも", "r": "らりるれろ",
    "g": "がぎぐげご", "z": "ざじずぜぞ", "d": "だぢづでど",
    "b": "ばびぶべぼ", "p": "ぱぴぷぺぽ",
}.items():
    _ROMAJI.update({f"{_consonant}{vowel}": character for vowel, character in zip("aiueo", _kana) if character != " "})


def roman_to_hiragana(value: str) -> str:
    """Add phonetic search aliases for romanized Japanese names, not translations."""
    text = value.casefold().split("(", 1)[0].replace(" ", "")
    if not re.fullmatch(r"[a-z]+", text):
        return ""
    result = []
    index = 0
    while index < len(text):
        if index + 1 < len(text) and text[index] == text[index + 1] and text[index] not in "aeioun":
            result.append("っ")
            index += 1
            continue
        if text[index] == "n" and (index + 1 == len(text) or text[index + 1] not in "aeiouy"):
            result.append("ん")
            index += 1
            continue
        match = next((text[index:index + size] for size in (3, 2, 1) if text[index:index + size] in _ROMAJI), None)
        if not match:
            return ""
        result.append(_ROMAJI[match])
        index += len(match)
    return "".join(result)


@dataclass(frozen=True)
class CharacterAlias:
    display: str
    search_terms: tuple[str, ...]


# The roster follows https://bang-dream-on.bushimo.jp/ . Short Latin forms include
# user-requested nicknames and unambiguous abbreviations of the official names.
# Ave Mujica members need both their civilian and stage names for card search.
CHARACTER_GROUPS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("灯", ("高松燈",), ("tmr", "tomori", "灯", "燈")),
    ("爱音", ("千早愛音",), ("anon", "爱音", "愛音")),
    ("乐奈", ("要楽奈", "要乐奈"), ("rana", "乐奈", "楽奈")),
    ("素世", ("長崎そよ", "长崎爽世", "长崎素世"), ("soyo", "素世", "爽世", "そよ")),
    ("立希", ("椎名立希",), ("rikki", "rkk", "taki", "立希")),
    ("初华", ("三角初華", "三角初华", "ドロリス"), ("uika", "uik", "doloris", "dls", "初华", "初華")),
    ("睦", ("若葉睦", "モーティス"), ("mtm", "mutsumi", "mortis", "睦", "若叶睦", "若葉睦")),
    ("海铃", ("八幡海鈴", "八幡海铃", "ティモリス"), ("umiri", "umr", "timoris", "海铃", "海鈴")),
    ("喵梦", ("祐天寺にゃむ", "祐天寺若麦", "アモーリス"), ("nyamu", "nym", "amoris", "にゃむ", "喵梦")),
    ("祥子", ("豊川祥子", "丰川祥子", "オブリビオニス"), ("skk", "saki", "sakiko", "oblivionis", "祥子")),
    ("阿拉蕾", ("仲町あられ", "仲町阿拉蕾"), ("arl", "arale", "阿拉蕾", "あられ")),
    ("野乃花", ("宮永ののか", "宫永野乃花"), ("nnk", "nonoka", "野乃花", "ののか")),
    ("峰月律", ("峰月律",), ("rts", "ritsu", "峰月律")),
    ("藤都子", ("藤都子",), ("myk", "miyako", "藤都子")),
    ("千石由乃", ("千石ユノ",), ("yuno", "千石由乃", "千石ユノ")),
    ("汐见萤", ("汐見蛍",), ("htr", "hotaru", "汐见萤", "汐見蛍")),
    ("伊泽枣", ("伊沢なつめ", "伊泽枣", "伊泽夏目"), ("ntsm", "natsume", "伊泽枣", "伊泽夏目", "伊沢なつめ")),
    ("琴平凪", ("琴平凪",), ("nagi", "琴平凪")),
    ("滨崎茉幌", ("浜崎まほろ", "滨崎茉幌", "滨崎真幌"), ("mhr", "mahoro", "滨崎茉幌", "滨崎真幌", "浜崎まほろ")),
    ("和泉朋花", ("和泉朋花",), ("hka", "houka", "和泉朋花")),
    ("须贺蕾叶", ("須賀蕾叶",), ("raika", "rka", "须贺蕾叶", "須賀蕾叶")),
    ("马桥心玖", ("馬橋心玖",), ("miku", "mku", "马桥心玖", "馬橋心玖")),
    ("矢仓蓬咲", ("矢倉蓬咲",), ("ymg", "yomogi", "矢仓蓬咲", "矢倉蓬咲")),
    ("梅里千樱梨", ("梅里ちえり", "梅里千樱梨", "梅里千绘里"), ("chr", "chieri", "梅里千樱梨", "梅里千绘里", "梅里ちえり")),
    ("四宫宁月", ("四宮寧月",), ("szk", "shizuku", "四宫宁月", "四宮寧月")),
)

CHARACTER_ALIASES: dict[str, CharacterAlias] = {
    normalize(name): CharacterAlias(display, search_terms)
    for display, search_terms, names in CHARACTER_GROUPS
    for name in (*search_terms, *names)
}
for _display, _terms, _names in CHARACTER_GROUPS:
    for _term in _names:
        if _term.isascii() and len(_term) > 3:
            _kana = roman_to_hiragana(_term)
            if _kana:
                CHARACTER_ALIASES.setdefault(normalize(_kana), CharacterAlias(_display, _terms))


def resolve_character_alias(query: str) -> CharacterAlias | None:
    return CHARACTER_ALIASES.get(normalize(query))


def character_identity(name: str) -> str:
    """Treat an Ave Mujica stage name and its civilian name as one character."""
    for part in name.split("/"):
        alias = resolve_character_alias(part.strip())
        if alias:
            return alias.display
    return name.strip()


@dataclass(frozen=True)
class CatalogView:
    """Borrowed catalog references; consumers must not mutate records or mappings."""

    songs: list[Song]
    cards: list[Card]
    support_cards: list[SupportCard]
    metadata: dict[str, Any]
    cache_state: str
    last_successful_sync_at: str | None
    characters: tuple[CharacterInfo, ...] = ()
    gachas: tuple[GachaInfo, ...] = ()
    activities: tuple[ActivityInfo, ...] = ()
    activity_calendars: dict = field(default_factory=dict)
    records_version: str | None = None
    source_snapshot: dict | None = None

    def release_days(self, resource, records, region, difficulty):
        from .sources.haneoka.catalog_dates import release_days
        return release_days(self, resource, records, region, difficulty)


def regional_catalog(catalog: CatalogView) -> CatalogView:
    """Restrict operational joins to the selected edition of the captured guide."""
    if not isinstance(catalog, CatalogView) or catalog.source_snapshot is None:
        return catalog
    server = catalog.metadata.get("catalog_server")
    if not server:
        return catalog
    doc = catalog.source_snapshot["documents"][server]
    if (len(catalog.songs) == len(doc["songs"]) and len(catalog.cards) == len(doc["cards"])
            and len(catalog.support_cards) == len(doc["support-cards"])
            and len(catalog.characters) == len(doc["characters"])):
        return catalog
    return replace(catalog, records_version=None,
                   songs=[s for s in catalog.songs if str(s.id) in doc["songs"]],
                   cards=[c for c in catalog.cards if str(c.id) in doc["cards"]],
                   support_cards=[c for c in catalog.support_cards if str(c.id) in doc["support-cards"]],
                   characters=tuple(c for c in catalog.characters if str(c.id) in doc["characters"]))


@dataclass(frozen=True)
class SongNames:
    song: Song
    titles: tuple[str, ...]
    bands: tuple[str, ...] = ()
    primary_band: str = ""
    phonetic: str = ""

    @classmethod
    def from_song(cls, song, *, include_bands=True):
        names = (song.title, *song.titles, *song.localized.get("title", {}).values())
        aliases = []
        bands = {normalize(b) for b in (song.band, *song.localized.get("band", {}).values())}
        for title in names:
            match = re.fullmatch(r"(.+?)\s*\((.+?)\s+ver\.?\)", unicodedata.normalize("NFKC", title), re.I)
            if match and normalize(match[2]) in bands:
                aliases.append(match[1])
        titles = tuple(dict.fromkeys(normalize(value) for value in (*names, *aliases) if value))
        if not include_bands:
            return cls(song, titles)
        primary = normalize(song.band)
        bands = (primary, *(normalize(value) for value in song.localized.get("band", {}).values()))
        phonetic = normalize(roman_to_hiragana(song.localized.get("title", {}).get("en", "")))
        return cls(song, titles, bands, primary, phonetic)


@dataclass(frozen=True, init=False)
class SongNameIndex:
    '''Normalized song names and IDs from one Catalog publication.'''
    rows: tuple[SongNames, ...]
    exact: dict[str, tuple[Song, ...]]
    band_names: frozenset[str]

    def __init__(self, songs):
        rows = tuple(map(SongNames.from_song, songs))
        exact = {}
        for row in rows:
            for name in {*row.titles, str(row.song.id)}:
                exact.setdefault(name, []).append(row.song)
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "exact", {name: tuple(items) for name, items in exact.items()})
        object.__setattr__(self, "band_names", frozenset(name for row in rows for name in row.bands))


class SongRepository:
    CACHE_SCHEMA = 4

    def __init__(self, data_base: str, cache_file: Path, cache_ttl_hours: float = 6, *,
                 chart_source="moenotes", data_source="yume", haneoka_token_file=None) -> None:
        if data_source not in {"yume", "haneoka"}:
            raise ValueError("unsupported main data source")
        self.data_source = data_source
        self.haneoka_token_file = haneoka_token_file
        self._catalog_repository = None
        self._records_publication = None
        self._source_publication = None
        self._captured_catalog = None
        self._allow_unpublished = False
        self._query_owner = None
        if chart_source not in {"moenotes", "haneoka"}:
            raise ValueError("unsupported chart source")
        self.chart_source = chart_source
        self.data_base = data_base.rstrip("/")
        self.cache_file = cache_file
        self.cache_ttl_hours = cache_ttl_hours
        self._song_lock = RLock()
        self._catalog_refresh_lock = RLock()
        self.songs: list[Song] = []
        self.cards: list[Card] = []
        self.support_cards: list[SupportCard] = []
        self.characters: tuple[CharacterInfo, ...] = ()
        self.gachas: tuple[GachaInfo, ...] = ()
        self.activities: tuple[ActivityInfo, ...] = ()
        self.activity_calendars = {}
        from .sources.haneoka.activity_announcements import ActivityAnnouncements
        self.activity_announcements = ActivityAnnouncements()
        from .sources.haneoka.public_queries import PublicQueries
        self.public_queries = PublicQueries()
        self.metadata: dict[str, Any] = {}
        self._detail_cards: dict[int, Card] = {}
        self._detail_support_cards: dict[int, SupportCard] = {}
        self.cache_state = "unknown"
        self.last_successful_sync_at: str | None = None
        from .sources.haneoka.song_metrics import SongMetricsRepository
        self.song_metrics = SongMetricsRepository(documents=self._metrics_documents)
        self.song_traits = SongTraitsRepository(cache_file.with_name("haneoka-song-traits-jp.json"))
        from .sources.moenotes_events import EventCutoffRepository
        self.event_cutoffs = EventCutoffRepository(cache_file.parent / "moenotes-cutoff-v1")

    def _metrics_documents(self, server, identity):
        source = self._catalog_repository
        return source.metrics_documents(server, identity) if source is not None else None

    def refresh_song_traits(self) -> None:
        """Run off the QQ event loop; source failure cannot invalidate the main catalog."""
        if self.data_source == "haneoka":
            return  # Traits already belong to the complete main snapshot.
        self.song_traits.refresh()
        with self._song_lock:
            self.songs = self.song_traits.apply(self.songs)

    def load(self, refresh: bool = False, *, prefer_public_cache: bool = False) -> None:
        if self.data_source == "haneoka":
            self._load_haneoka(refresh, prefer_public_cache=prefer_public_cache)
            return
        if refresh:
            self.refresh()
            return
        if not self._cache_is_fresh():
            try:
                self.refresh()
                return
            except DataError:
                if not self.cache_file.exists():
                    raise
                self._load_cache()
                self.cache_state = "stale"
                return
        self._load_cache()
        if (self.metadata.get("schema") != self.CACHE_SCHEMA
                or not self.metadata.get("member_skill_index_complete", False)
                or self.metadata.get("card_catalog_version") != 1):
            try:
                self.refresh()
            except DataError:
                if self.cache_state != "unsaved":
                    self.cache_state = "stale"
            return
        self.cache_state = "cached"

    def refresh(self, *, scheduled=False) -> None:
        if self.data_source == "haneoka":
            self._load_haneoka(True, scheduled=scheduled)
            return
        from .sources import yatta
        if self.data_base != yatta.BASE:
            raise DataError("仅允许 Project Yume 作为游戏数据源")
        if not (self.songs or self.cards or self.support_cards) and self.cache_file.exists():
            # Prime cold-start detail fallback only from a completely valid cache.
            try:
                self._load_cache()
            except DataError:
                pass  # A damaged/foreign cache cannot prevent a successful refresh.
        try:
            from concurrent.futures import ThreadPoolExecutor
            names = ("characters", "membercards", "songs", "songsmeta", "supportcards")
            with ThreadPoolExecutor(max_workers=5) as pool:
                payloads = list(pool.map(lambda name: yatta.fetch_json(f"{yatta.MASTER}/{name}.json"), names))
            songs, cards = yatta.build_data(*payloads[:4])
            support_cards = yatta.build_support_cards(payloads[0], payloads[4], payloads[1].get("refs", {}).get("musicTags", {}))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.cache_state = "stale" if self.songs or self.cache_file.exists() else "unknown"
            raise DataError(f"Project Yume 数据同步失败，已保留原缓存：{exc}") from exc
        previous_details = {card.id: card for card in self.cards if card.skills}

        def fetch_member_detail(card: Card) -> Card:
            try:
                return self._merge_card_detail(card, yatta.card_detail(card.id))
            except (OSError, ValueError, KeyError, TypeError):
                previous = previous_details.get(card.id)
                if previous is None:
                    return card
                return replace(
                    card, performance=previous.performance, technic=previous.technic,
                    visual=previous.visual, skill_name=previous.skill_name, skills=previous.skills,
                    catalog={**previous.catalog, **card.catalog, "detail_stale": True},
                    localized={**card.localized,
                               "skill_name": previous.localized.get("skill_name", {})},
                )

        with ThreadPoolExecutor(max_workers=min(8, max(1, len(cards)))) as pool:
            cards = list(pool.map(fetch_member_detail, cards))
        detail_count = sum(bool(card.skills) for card in cards)

        previous_support = {card.id: card for card in self.support_cards if card.skills}
        def fetch_support_detail(card: SupportCard) -> SupportCard:
            try:
                return self._merge_support_detail(card, yatta.support_card_detail(card.id))
            except (OSError, ValueError, KeyError, TypeError):
                old = previous_support.get(card.id)
                return replace(card, skills=old.skills,
                               catalog={**old.catalog, **card.catalog, "detail_stale": True}) if old else card
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(support_cards)))) as pool:
            support_cards = list(pool.map(fetch_support_detail, support_cards))

        with self._song_lock:
            self.songs = self.song_traits.apply(songs)
        self.cards = cards
        self.support_cards = support_cards
        self._detail_cards.clear()
        self._detail_support_cards.clear()
        self.metadata = {
            "source": yatta.BASE, "data_version": "Project Yume public JSON",
            "upstream_fetched_at": None,
            "cached_at": datetime.now(timezone.utc).isoformat(),
            "song_count": len(songs), "card_count": len(cards),
            "support_card_count": len(support_cards), "schema": self.CACHE_SCHEMA,
            "member_card_detail_count": detail_count,
            "member_skill_index_complete": bool(cards) and detail_count == len(cards),
            "card_catalog_version": 1 if all(c.catalog.get("detail_loaded") for c in cards + support_cards) else 0,
        }
        try:
            self._save_cache()
        except OSError as exc:
            self.cache_state = "unsaved"
            raise DataError("数据已获取，但本地缓存保存失败") from exc
        self.last_successful_sync_at = self.metadata["cached_at"]
        self.cache_state = "fresh"

    def _haneoka_catalog(self):
        from .sources.haneoka.catalog import CatalogRepository
        if self._catalog_repository is None:
            self._catalog_repository = CatalogRepository(
                self.cache_file.with_name("haneoka-catalog-jp-v1.json"), self.cache_ttl_hours,
                token_file=self.haneoka_token_file,
            )
        return self._catalog_repository

    def _clear_catalog(self):
        with self._song_lock:
            self.songs, self.cards, self.support_cards = [], [], []
            self.characters, self.gachas, self.activities = (), (), ()
            self.activity_calendars = {}
            self.metadata, self.cache_state = {}, "unknown"
            self.last_successful_sync_at = None
            self._records_publication = self._source_publication = None
            self._detail_cards.clear()
            self._detail_support_cards.clear()

    def _set_publication(self, publication, records, metadata, info, state):
        self._captured_catalog = None
        self.songs, self.cards, self.support_cards = records
        self._records_publication = records
        self._source_publication = publication
        self.characters, self.gachas, self.activities = info.characters, info.gachas, info.activities
        self.activity_calendars = info.activity_calendars
        self.metadata, self.cache_state = metadata, state
        self.last_successful_sync_at = metadata["last_successful_sync_at"]
        self._detail_cards, self._detail_support_cards = {}, {}

    def _load_haneoka(self, refresh=False, *, prefer_public_cache=False, scheduled=False):
        with self._catalog_refresh_lock:
            source = self._haneoka_catalog()
            try:
                records, metadata, info = source.load_with_info(
                    refresh, prefer_public_cache=prefer_public_cache, scheduled=scheduled)
            except DataError:
                if self.haneoka_token_file is not None:
                    self._clear_catalog()
                raise
            with self._song_lock:
                self._set_publication(source.saved_publication, records, metadata, info, source.state)
            if refresh and self._query_owner is None and self.haneoka_token_file is not None:
                if scheduled and source.state == "cached":
                    source.refresh_authorized(current=source.saved["identities"], renew=True)
                else:
                    source.refresh_authorized()

    @property
    def song_name_index(self):
        publication = self._records_publication
        if publication is not None and publication[0] is self.songs:
            return getattr(publication, "song_name_index", None)
        return None

    def capture_catalog(self) -> CatalogView:
        """Capture related Haneoka publication fields without source I/O.

        Hashing, indexing and presentation happen after releasing the lock.
        Haneoka writers replace these references; this is not a deep freeze or
        a new atomic-publication guarantee for the legacy Yume refresh path.
        """
        if self._captured_catalog is not None:
            return self._captured_catalog
        with self._song_lock:
            publication = self._records_publication
            state = self.cache_state
            source = self._source_publication.snapshot if self._source_publication is not None else None
            metadata = self.metadata
            if self.data_source == 'haneoka' and source is not None:
                clock = self._catalog_repository.clock if self._catalog_repository is not None else time.time
                checked = metadata.get('identity_checked_at', source.get('fetched_at'))
                if type(checked) in (int, float):
                    age = clock() - checked
                    if age < 0 or age >= self.cache_ttl_hours * 3600:
                        state = 'stale'
            # The digest belongs to the final converted records. Replacing a
            # collection outside the Haneoka owner falls back to the full hash.
            version = (getattr(publication, 'fingerprint', None)
                       if self.data_source == 'haneoka' and publication is not None
                       and all(current is captured for current, captured in
                               zip((self.songs, self.cards, self.support_cards), publication)) else None)
            return CatalogView(self.songs, self.cards, self.support_cards, self.metadata,
                               state, self.last_successful_sync_at,
                               self.characters, self.gachas, self.activities, self.activity_calendars, version,
                               source)

    def capture_query_view(self):
        """Borrow one published Haneoka catalog for a complete local query.

        Methods remain bound to this view, so search/detail helpers cannot read
        later publications from the live owner. Independent Meta/ranking sources
        keep their own currentness contracts. Legacy Yume remains unchanged.
        """
        if self.data_source != 'haneoka' or self._captured_catalog is not None:
            return self
        with self._song_lock:
            captured = self.capture_catalog()
            captured = replace(captured, metadata=deepcopy(captured.metadata))
            view = copy(self)
            view._captured_catalog = captured
            view.songs, view.cards, view.support_cards = captured.songs, captured.cards, captured.support_cards
            view.metadata, view.cache_state = captured.metadata, captured.cache_state
            view.last_successful_sync_at = captured.last_successful_sync_at
            view.characters, view.gachas, view.activities = captured.characters, captured.gachas, captured.activities
            view.activity_calendars = captured.activity_calendars
            view._detail_cards, view._detail_support_cards = {}, {}
            return view

    def for_query_region(self, region):
        """Project only the already selected public or authorized query snapshot."""
        view = self.capture_query_view()
        if region.catalog == 'jp':
            return view
        if view._source_publication is None or view._catalog_repository is None:
            raise DataError('No regional catalog published')
        result = view._catalog_repository.regional_result(
            view._source_publication, region, stale=view.cache_state == 'stale')
        local = copy(view)
        metadata = {**view.metadata, **result[1]}
        local._set_publication(view._source_publication, result[0], metadata, result.info, view.cache_state)
        return local.capture_query_view()

    def for_query_access(self, allow_unpublished: bool):
        """Select an already published catalog without waiting for source I/O."""
        if self.data_source != 'haneoka':
            return self
        owner = self._query_owner or self
        allowed = (allow_unpublished is True
                   and getattr(CURRENT_POLICY.get(), 'haneoka_unpublished', False) is True)
        with owner._song_lock:
            view = copy(owner)
            view._query_owner = owner
            view._allow_unpublished = allowed
            source = owner._catalog_repository
            if allowed and source is not None and source.token_file == owner.haneoka_token_file:
                catalog = source.authorized_catalog()
                if catalog is not None:
                    view._set_publication(catalog.publication, *catalog.result, catalog.result.info, 'fresh')
            return view.capture_query_view()

    def current_query_view(self):
        """Verify the release and any resource permission off the request loop."""
        if self.data_source != 'haneoka':
            raise DataError('Current natural queries require the verified Haneoka catalog adapter')
        with self._catalog_refresh_lock:
            source = self._haneoka_catalog()
            allowed = (self._allow_unpublished and source.token_file == self.haneoka_token_file
                       and getattr(CURRENT_POLICY.get(), 'haneoka_unpublished', False) is True)
            publication, result = source.current_query_publication(allow_unpublished=allowed)
            view = copy(self)
            view._allow_unpublished = allowed
            view._set_publication(publication, *result, result.info, 'fresh')
            return view

    def check_catalog_upstream(self):
        with self._catalog_refresh_lock:
            if self._catalog_repository is None:
                raise DataError('Catalog is not initialized')
            identities=self._catalog_repository.probe_identities()
            return {server:value['releaseId'] for server,value in identities.items()}

    def capture_source_snapshot(self):
        """Get the public source for artwork preparation at the published release."""
        if self._captured_catalog is not None:
            source = self._catalog_repository
            return source.public_snapshot_for(self._source_publication) if source is not None else None
        with self._catalog_refresh_lock:
            source = self._catalog_repository
            return source.public_snapshot_for(self._source_publication, ensure_current=True) if source is not None else None

    def synchronize_catalog(self, force=False, expected=None):
        """Administrative refresh through the existing serialized publication owner."""
        if self.data_source != 'haneoka':
            raise DataError('Catalog synchronization requires Haneoka')
        with self._catalog_refresh_lock:
            if expected is not None and any(self.metadata.get(k) != v for k,v in expected.items()):
                return {'code':'snapshot_changed','published':False,'persisted':None}
            source = self._haneoka_catalog()
            records, metadata, info, report = source.synchronize_with_info(force)
            if records is not None:
                with self._song_lock:
                    self._set_publication(source.saved_publication, records, metadata, info, source.state)
                if self._query_owner is None and self.haneoka_token_file is not None:
                    current = source.saved["identities"] if report["code"] == "upstream_unchanged" else None
                    source.refresh_authorized(current=current)
            elif self.haneoka_token_file is not None:
                self._clear_catalog()
            return report

    def card_with_detail(self, card: Card) -> Card:
        if self.data_source == "haneoka":
            return card
        from .sources import yatta
        if card.id in self._detail_cards:
            return self._detail_cards[card.id]
        if card.skills:
            return card
        try:
            detailed = self._merge_card_detail(card, yatta.card_detail(card.id))
            self._detail_cards[card.id] = detailed
            return detailed
        except (OSError, ValueError, KeyError, TypeError):
            return card

    @staticmethod
    def _merge_card_detail(card: Card, raw: dict[str, Any]) -> Card:
        from .sources import yatta
        if not isinstance(raw, dict) or raw.get("id", card.id) != card.id:
            raise ValueError("member detail ID mismatch")
        stats = raw.get("statsMax") or []
        values = [int(value) for value in stats[:3]] if len(stats) >= 3 else [card.performance, card.technic, card.visual]
        skills = yatta.build_skills(raw.get("skills"))
        live_skill = next((skill for skill in skills if skill.kind == "liveSkill"), skills[0] if skills else None)
        return replace(
            card, performance=values[0], technic=values[1], visual=values[2], skills=skills,
            catalog={**card.catalog, **yatta.detail_catalog(raw)},
            skill_name=live_skill.name if live_skill else card.skill_name,
            localized={
                **card.localized,
                "skill_name": live_skill.localized.get("name", {}) if live_skill else card.localized.get("skill_name", {}),
            },
        )

    def member_skill_index_ready(self) -> bool:
        return bool(self.cards) and all(card.skills and (self.data_source != "haneoka" or
                                       card.catalog.get("skill_index_complete")) for card in self.cards)

    def support_card_with_detail(self, card: SupportCard) -> SupportCard:
        if self.data_source == "haneoka":
            return card
        from .sources import yatta
        if card.id in self._detail_support_cards:
            return self._detail_support_cards[card.id]
        if card.catalog.get("detail_loaded"):
            return card
        try:
            raw = yatta.support_card_detail(card.id)
            detailed = self._merge_support_detail(card, raw)
            self._detail_support_cards[card.id] = detailed
            return detailed
        except (OSError, ValueError, KeyError, TypeError):
            return card

    @staticmethod
    def _merge_support_detail(card: SupportCard, raw: dict[str, Any]) -> SupportCard:
        from .sources import yatta
        if not isinstance(raw, dict) or raw.get("id", card.id) != card.id:
            raise ValueError("support detail ID mismatch")
        stats = raw.get("statsMax") or []
        values = [int(v) for v in stats[:3]] if len(stats) >= 3 else [card.performance, card.technic, card.visual]
        return replace(card, performance=values[0], technic=values[1], visual=values[2],
                       skills=yatta.build_skills(raw.get("skills")),
                       catalog={**card.catalog, **yatta.detail_catalog(raw)})

    def _save_cache(self) -> None:
        # The updater shares this file with the previous release. Its schema-2
        # reader passes card rows straight to Card(**row), so new fields belong
        # in top-level extensions that it safely ignores. Keep one atomic file.
        notes_known = {str(song.id): {chart.difficulty: chart.notes is not None
                                     for chart in song.charts} for song in self.songs}
        payload = {
            "metadata": {**self.metadata, "schema": 2,
                         "extended_schema": self.metadata.get("schema", self.CACHE_SCHEMA),
                         # The previous release preserves metadata on load/save,
                         # but drops unknown top-level extensions. A full legacy
                         # refresh rebuilds metadata, so its zero stays unverified.
                         "chart_notes_known": notes_known},
            "songs": [
                {**{k: v for k, v in asdict(song).items() if k not in {"traits", "catalog"}},
                 "charts": [{**asdict(chart), "notes": chart.notes if chart.notes is not None else 0}
                            for chart in song.charts]}
                for song in self.songs
            ],
            "chart_notes_known": notes_known,
            "song_catalog": {str(song.id): song.catalog for song in self.songs},
            "cards": [{key: value for key, value in asdict(card).items() if key not in {"skills", "catalog"}}
                      for card in self.cards],
            "member_skills": {str(card.id): [asdict(skill) for skill in card.skills]
                              for card in self.cards},
            "support_cards": [{k: v for k, v in asdict(card).items() if k != "catalog"} for card in self.support_cards],
            "card_catalog": {"member": {str(c.id): c.catalog for c in self.cards},
                             "support": {str(c.id): c.catalog for c in self.support_cards}},
        }
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_file.with_suffix(self.cache_file.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.cache_file)

    def _cache_is_fresh(self) -> bool:
        if not self.cache_file.exists():
            return False
        age_hours = (time.time() - self.cache_file.stat().st_mtime) / 3600
        return age_hours < self.cache_ttl_hours

    def _load_cache(self) -> None:
        try:
            payload = json.loads(self.cache_file.read_text(encoding="utf-8"))
            metadata = dict(payload["metadata"])
            if metadata.get("schema") == 2:
                metadata["schema"] = metadata.get("extended_schema", 2)
            songs = [
                Song(
                    **{key: value for key, value in row.items() if key not in {"charts", "titles", "catalog"}},
                    catalog=row.get("catalog", payload.get("song_catalog", {}).get(str(row["id"]), {})),
                    titles=tuple(row["titles"]),
                    charts=tuple(Chart(**{**chart, "notes": self._cached_notes(payload, row["id"], chart)})
                                 for chart in row["charts"]),
                )
                for row in payload["songs"]
            ]
            cards = [Card(
                **{key: value for key, value in row.items() if key not in {"skills", "catalog"}},
                catalog=row.get("catalog", payload.get("card_catalog", {}).get("member", {}).get(str(row["id"]), {})),
                skills=tuple(Skill(**skill) for skill in row.get(
                    "skills", payload.get("member_skills", {}).get(str(row["id"]), []))),
            ) for row in payload.get("cards", [])]
            support_cards = [SupportCard(
                **{key: value for key, value in row.items() if key not in {"characters", "skills", "catalog"}},
                characters=tuple(row.get("characters", [])),
                catalog=row.get("catalog", payload.get("card_catalog", {}).get("support", {}).get(str(row["id"]), {})),
                skills=tuple(Skill(**skill) for skill in row.get("skills", [])),
            ) for row in payload.get("support_cards", [])]
        except Exception as exc:
            raise DataError(f"本地缓存损坏：{self.cache_file} ({exc})") from exc
        from .sources import yatta
        if (metadata.get("source") != yatta.BASE
                or metadata.get("schema") not in {2, 3, self.CACHE_SCHEMA}):
            raise DataError("缓存来自旧数据源，请重新运行 sync")
        self.metadata = metadata
        self.cards = cards
        self.support_cards = support_cards
        self.last_successful_sync_at = self.metadata.get("cached_at")
        with self._song_lock:
            self.songs = self.song_traits.apply(songs)

    @staticmethod
    def _cached_notes(payload: dict, song_id: int, chart: dict) -> int | None:
        value = known_notes(chart.get("notes"))
        states = payload.get("chart_notes_known",
                             payload.get("metadata", {}).get("chart_notes_known", {}))
        state = states.get(str(song_id), {}).get(chart["difficulty"])
        if state is False or (value == 0 and state is not True):
            return None
        return value

    def search(self, query: str, limit: int = 5) -> list[Song]:
        needle = normalize(query)
        if not needle:
            return []
        if needle.isdigit():
            exact = [song for song in self.songs if song.id == int(needle)]
            if exact:
                return exact

        ranked: list[tuple[float, Song]] = []
        for song in self.songs:
            variants = [name for fields in song.localized.values() for name in fields.values()]
            phonetic = roman_to_hiragana(song.localized.get("title", {}).get("en", ""))
            choices = [normalize(title) for title in (*song.titles, song.band, *variants, phonetic) if title]
            if needle in choices:
                score = 1.0
            elif any(needle in choice for choice in choices):
                score = 0.9
            else:
                score = max((SequenceMatcher(None, needle, choice).ratio() for choice in choices), default=0)
            fuzzy_threshold = 0.75 if len(needle) <= 3 else 0.62
            if score >= fuzzy_threshold:
                ranked.append((score, song))
        ranked.sort(key=lambda pair: (-pair[0], pair[1].id))
        return [song for _, song in ranked[:limit]]

    def search_cards(self, query: str, limit: int = 8) -> list[Card]:
        alias = resolve_character_alias(query)
        needle = normalize(query)
        if not needle:
            return []
        if needle.isdigit():
            exact = [card for card in self.cards if card.id == int(needle)]
            if exact:
                return exact
        if alias:
            terms = tuple(normalize(term) for term in alias.search_terms)
            matches = [
                card for card in self.cards
                if any(term in normalize(name) for term in terms
                       for name in (card.character, *card.localized.get("character", {}).values()))
            ]
            matches.sort(key=lambda card: (-card.rarity, card.id))
            return matches[:limit]
        ranked = []
        for card in self.cards:
            variants = [name for fields in card.localized.values() for name in fields.values()]
            choices = [normalize(name) for name in (card.title, card.character, card.band, *variants)]
            if needle in choices:
                score = 1.0
            elif any(needle in choice for choice in choices):
                score = 0.9
            else:
                score = max((SequenceMatcher(None, needle, choice).ratio() for choice in choices), default=0)
            if score >= (0.75 if len(needle) <= 3 else 0.62):
                ranked.append((score, card))
        ranked.sort(key=lambda pair: (-pair[0], -pair[1].rarity, pair[1].id))
        return [card for _, card in ranked[:limit]]

    def search_support_cards(self, query: str, limit: int = 8) -> list[SupportCard]:
        alias = resolve_character_alias(query)
        needle = normalize(query)
        if not needle:
            return []
        if needle.isdigit():
            exact = [card for card in self.support_cards if card.id == int(needle)]
            if exact:
                return exact
        if alias:
            terms = tuple(normalize(term) for term in alias.search_terms)
            matches = [
                card for card in self.support_cards
                if any(term in normalize(name) for term in terms for name in (
                    *card.characters, card.character, *card.localized.get("character", {}).values(),
                ))
            ]
            matches.sort(key=lambda card: (-card.rarity, card.id))
            return matches[:limit]
        ranked: list[tuple[float, SupportCard]] = []
        for card in self.support_cards:
            variants = [name for fields in card.localized.values() for name in fields.values()]
            choices = [normalize(name) for name in (card.title, card.character, *card.characters, *variants)]
            if needle in choices:
                score = 1.0
            elif any(needle in choice for choice in choices):
                score = 0.9
            else:
                score = max((SequenceMatcher(None, needle, choice).ratio() for choice in choices), default=0)
            if score >= (0.75 if len(needle) <= 3 else 0.62):
                ranked.append((score, card))
        ranked.sort(key=lambda pair: (-pair[0], -pair[1].rarity, pair[1].id))
        return [card for _, card in ranked[:limit]]
