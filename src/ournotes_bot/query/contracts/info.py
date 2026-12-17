# L3
# Input: Captured activity, gacha, character and ranking facts prepared by query modules.
# Output: Pure immutable views shared by complete text and image replies.
# Pos: Query / Contracts; no source, rendering or platform dependencies.
# Effects: None.
"""Captured text, tables and time series for information replies."""
from dataclasses import dataclass, field
from typing import Literal
from ...domain.arena_history import ArenaPlayer, ArenaResult
from ...domain.info_catalog import ActivityInfo, CharacterInfo, GachaInfo


@dataclass(frozen=True)
class StageRound:
    start: int
    end: int
    attribute: int
    missions: tuple[int, ...]


@dataclass(frozen=True)
class StageBand:
    band: int
    name: str
    current: StageRound | None
    upcoming: tuple[StageRound, ...]
    has_rules: bool


@dataclass(frozen=True)
class ArenaView:
    region: str
    season: int
    start: int
    end: int
    status: str
    solo: bool
    bands: tuple[StageBand, ...]
    standings: ArenaResult | None
    players: tuple[tuple[int, ArenaPlayer], ...] = ()
    all_bands: tuple[ArenaResult, ...] = ()
    player_frames: tuple = field(default=(), repr=False)
    date_label: str = ""
    card_catalogs: tuple = field(default=(), repr=False, compare=False)


@dataclass(frozen=True)
class InfoSchedule:
    identity: str
    status: str
    start: str
    end: str
    zone: str = '日本时间 UTC+9'
    stale: bool = False
    end_reminder: str = ''


@dataclass(frozen=True)
class RankingLine:
    label: str
    points: tuple[tuple[int, int, bool], ...]  # Time in ms, score, break before.
    highlight: bool = False


@dataclass(frozen=True)
class RankingPlot:
    title: str
    region: str
    lines: tuple[RankingLine, ...]
    start_ms: int | None
    end_ms: int | None
    elapsed: bool = False


@dataclass(frozen=True)
class InfoRow:
    title: str
    body: tuple[str, ...] = ()
    image_url: str = ""
    command: str = ""
    label: str = ""
    rarity: int | None = None
    image_kind: Literal["square", "wide", "portrait"] = "square"
    group: str = ""
    kind: Literal["row", "fact", "prose", "links", "card", "song", "schedule", "banner", "standing", "bonus", "gallery", "recruitment", "bonus-summary"] = "row"
    attribute_url: str = ""
    schedule: InfoSchedule | None = None
    display_title: str = ""
    tags: tuple[str, ...] = ()
    children: tuple['InfoRow', ...] = ()
    table: tuple[tuple[str, ...], ...] = ()
    icons: tuple[str, ...] = ()
    game_icon: str = ''
    reference: tuple[int, int] | None = None
    position: int | None = None
    point_state: str | None = None
    song_id: int | None = None
    bonus_refs: tuple[tuple[int, int], ...] = ()
    prize_rate: float | None = None
    plot: RankingPlot | None = None
    highlight: bool = False


@dataclass(frozen=True)
class CardFace:
    kind: int
    id: int
    title: str
    image: str
    rarity: int | None
    attribute: int | None
    names: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ActivitySheet:
    records: tuple[ActivityInfo, ...]
    server: str
    offset: int
    stale: bool
    has_status: bool = True
    date_label: str = ""
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class GachaSheet:
    records: tuple[GachaInfo, ...]
    heading: str
    stale: bool
    cards: tuple[CardFace, ...] = ()
    events: tuple[ActivityInfo, ...] = ()
    tickets: tuple[GachaInfo, ...] = ()
    show_all: bool = False
    region: str = "jp"
    date_label: str = ""
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class InfoView:
    title: str
    subtitle: str = ""
    hero_url: str = ""
    rows: tuple[InfoRow, ...] = ()
    footer: tuple[str, ...] = ()
    layout: Literal["list", "detail", "character", "directory", "facts", "activity-summary"] = "list"
    presentation: Literal["", "activity", "gacha", "character", "arena"] = ""
    visual_footer: tuple[str, ...] | None = None
    hero_kind: Literal['banner', 'event'] = 'banner'
    hero_logo_url: str = ''
    characters: tuple[CharacterInfo, ...] = ()
    activity_sheet: ActivitySheet | None = None
    gacha_sheet: GachaSheet | None = None
    arena: ArenaView | None = None


@dataclass(frozen=True)
class CalendarTime:
    title: str
    at: float
    event_id: int | None = None


@dataclass(frozen=True)
class InfoAnswer:
    text: str
    status: str = "success"
    views: tuple[InfoView, ...] = ()
    evidence_expires_at: float | None = None
    calendar_time_status: Literal["exact", "related", "unavailable"] | None = None
    calendar_time: CalendarTime | None = None
    calendar_source_url: str | None = None
    calendar_time_withheld: bool = False
    recent_calendar_end: CalendarTime | None = None

    @property
    def catalog_only(self) -> bool:
        if len(self.views) != 1 or self.views[0].layout != 'detail':
            return False
        sheet = self.views[0].gacha_sheet
        return sheet is not None and 'detail' not in sheet.records[0].available_relations

    @property
    def public_text(self) -> str:
        return '暂无资料' if self.catalog_only else self.text


def row_text(row: InfoRow) -> str:
    return "\n".join(value for value in (row.group, row.title, row.label, *row.body, row.command,
                                         *(row_text(child) for child in row.children)) if value)


def view_text(view: InfoView) -> str:
    return "\n".join(value for value in (view.title, view.subtitle,
        *(row_text(row) for row in view.rows), *view.footer) if value)


def info_text(views: tuple[InfoView, ...]) -> str:
    return "\n\n".join(view_text(view) for view in views)
