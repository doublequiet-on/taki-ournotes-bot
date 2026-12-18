# L3
# Input: Validated same-release character, recruitment and event facts.
# Output: Pure immutable record contracts for deterministic information queries.
# Pos: Domain / information catalog; see ../../L2-Data.md.
# Effects/Dependencies: Standard library only; mappings are borrowed and never mutated.

from __future__ import annotations

from .attributes import ATTRIBUTE_NAMES
from dataclasses import dataclass, field


@dataclass(frozen=True, order=True)
class CardRef:
    resource_type: int  # 2: member card; 3: support card. IDs are scoped by type.
    id: int


@dataclass(frozen=True)
class CharacterInfo:
    id: int
    name: str
    names: dict[str, str]
    band_id: int | None = None
    band: str = ""
    band_names: dict[str, str] = field(default_factory=dict)
    order: int = 0
    image_url: str = ""
    face_url: str = ""
    color: str = ""
    fields: dict[str, dict[str, str]] = field(default_factory=dict)
    birthday: tuple[int, int] | None = None
    release: str = ""
    source_id: str = ""
    fetched_at: str = ""
    non_playable: bool | None = None


def character_options(people: tuple[CharacterInfo, ...]) -> tuple[CharacterInfo, ...]:
    return tuple(person for person in people if person.non_playable is not True)


@dataclass(frozen=True)
class NoticePeriod:
    server: str
    notice_id: int
    start_at: float
    end_at: float


@dataclass(frozen=True)
class GachaRate:
    resource_type: int
    rarity: int
    count: int
    weight: int


@dataclass(frozen=True)
class GachaItem:
    id: int
    title: str
    image_url: str
    count: int
    rate: float | None
    names: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class GachaPrize:
    card: CardRef
    rarity: int
    rate: float | None


@dataclass(frozen=True)
class GachaDraw:
    count: int
    currency: str
    price: int
    points: int
    limit: int
    reset_type: int
    pass_ids: tuple[int, ...]
    currency_image: str = ""
    first_price: int = 0
    guarantee_count: int = 0
    guarantee_rarity: int = 0
    guarantee_type: int = 0


@dataclass(frozen=True)
class GachaOffer:
    shop_id: int
    currency_type: int
    currency_id: int
    reward_type: int
    reward_id: int
    quantity: int
    cost: int
    limit: int
    reset_type: int
    start_at: float | None
    end_at: float | None
    title: str = ""
    image_url: str = ""
    notice: NoticePeriod | None = None
    ticket_pool_id: int | None = None


@dataclass(frozen=True)
class GachaPoolSize:
    total: int
    members: int
    all_ssr: bool


@dataclass(frozen=True)
class GachaInfo:
    id: int
    title: str
    names: dict[str, str]
    image_url: str = ""
    start_at: float | None = None
    end_at: float | None = None
    display_condition: int | None = None  # Raw condition; not account eligibility.
    category: str = ""
    limited: bool | None = None  # Source flag, not a promise of pool availability.
    pickup_cards: tuple[CardRef, ...] = ()
    featured_cards: tuple[CardRef, ...] = ()
    available_relations: frozenset[str] = frozenset()
    description: dict[str, str] = field(default_factory=dict)
    release: str = ""
    source_id: str = ""
    fetched_at: str = ""
    ticket_id: int | None = None
    ticket_from_event: bool = False
    prizes: tuple[GachaPrize, ...] = ()
    pool_size: GachaPoolSize | None = None
    draws: tuple[GachaDraw, ...] = ()
    offers: tuple[GachaOffer, ...] = ()
    notice: NoticePeriod | None = None
    ticket_title: str = ""
    ticket_image: str = ""
    ticket_source: str = ""
    ticket_obtain_until: float | None = None
    items: tuple[GachaItem, ...] = ()
    rates: tuple[GachaRate, ...] = ()
    slot_rule: str = ""
    special_draws: tuple[str, ...] = ()
    ticket_sale: NoticePeriod | None = None
    ticket_reward_count: int | None = None


CHALLENGE_EVENT = 1
TRIAL_EVENT = 2
ACTIVITY_ATTRIBUTES = ATTRIBUTE_NAMES


def activity_ranking_modes(row: dict) -> tuple[str, ...] | None:
    disabled = {
        '活动排名': row.get('rankingDisabled'),
        '挑战歌曲单曲榜': row.get('musicRankingDisabled'),
        '挑战歌曲总榜': row.get('totalMusicRankingDisabled'),
    }
    total_enabled = row.get('totalMusicRankingEnabled')
    if type(total_enabled) is bool:
        flag = disabled['挑战歌曲总榜']
        disabled['挑战歌曲总榜'] = None if flag is total_enabled else not total_enabled
    opened = tuple(name for name, flag in disabled.items() if flag is False)
    return opened if opened or all(flag is True for flag in disabled.values()) else None


@dataclass(frozen=True)
class ActivityFact:
    title: str
    lines: tuple[str, ...] = ()
    image_url: str = ''
    preview: bool = False
    table: tuple[tuple[str, ...], ...] = ()
    image_kind: str = 'square'
    group: str = ''
    reference: tuple[int, int] | None = None
    bonus_ranges: tuple[tuple[str, float, float], ...] = ()
    bonus_band_names: tuple[str, ...] = ()
    bonus_character_names: tuple[str, ...] = ()
    bonus_attribute: int | None = None
    card_only: bool = False
    gacha_id: str = ''
    reward_pt: int | None = None
    gacha_category: str = ""
    gacha_start_at: float | None = None
    gacha_end_at: float | None = None
    reward_label: str = ''
    card_attribute: int | None = None
    card_rarity: int | None = None
    bonus_constraint: int | None = None
    bonus_tiers: tuple[tuple[str, tuple[int | float | None, ...]], ...] = ()
    simple_target: bool = False


@dataclass(frozen=True)
class ActivitySection:
    name: str
    facts: tuple[ActivityFact, ...] = ()
    complete: bool = False
    unresolved_filters: frozenset[str] = frozenset()


@dataclass(frozen=True)
class TrialSong:
    id: int
    title: str
    image_url: str
    attribute: int | None
    regular_attribute: int | None
    published_at: float | None
    levels: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class ActivityInfo:
    id: int
    title: str
    names: dict[str, str]
    image_url: str = ""
    start_at: float | None = None
    end_at: float | None = None
    display_end_at: float | None = None
    bonus_cards: tuple[CardRef, ...] = ()
    reward_cards: tuple[CardRef, ...] = ()
    pickup_cards: tuple[CardRef, ...] = ()
    song_ids: tuple[int, ...] = ()  # Associated songs, not a challenge-song claim.
    available_relations: frozenset[str] = frozenset()
    description: dict[str, str] = field(default_factory=dict)
    release: str = ""
    source_id: str = ""
    fetched_at: str = ""
    detail_image_url: str = ""
    logo_url: str = ""
    details: tuple[ActivitySection, ...] = ()
    event_type_id: int | None = None
    ranking_modes: tuple[str, ...] | None = None
    trial_songs: tuple[TrialSong, ...] = ()
    challenge_songs: tuple[TrialSong, ...] = ()
    notice: NoticePeriod | None = None
    pt_cards: tuple[CardRef, ...] = ()
    exchange_cards: tuple[CardRef, ...] = ()
    featured_cards: tuple[CardRef, ...] = ()


@dataclass(frozen=True)
class InfoCatalog:
    characters: tuple[CharacterInfo, ...] = ()
    gachas: tuple[GachaInfo, ...] = ()
    activities: tuple[ActivityInfo, ...] = ()
    available: frozenset[str] = frozenset()
    activity_calendars: dict[str, ActivityCalendar] = field(default_factory=dict)


@dataclass(frozen=True)
class ActivityCalendar:
    records: tuple[ActivityInfo, ...]
    release: str
    source_id: str
    fetched_at: str


@dataclass(frozen=True)
class AnnouncedActivity:
    title: str
    start_at: float
    url: str
    observed_at: str
    expires_at: float | None = None
