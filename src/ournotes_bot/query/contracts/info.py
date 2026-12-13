# L3
# Input: Captured activity, gacha, character and ranking facts prepared by query modules.
# Output: Pure immutable views shared by complete text and image replies.
# Pos: Query / Contracts; no source, rendering or platform dependencies.
# Effects: None.
"""Captured text, tables and time series for information replies."""
from dataclasses import dataclass
from typing import Literal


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


def row_text(row: InfoRow) -> str:
    return "\n".join(value for value in (row.group, row.title, row.label, *row.body, row.command,
                                         *(row_text(child) for child in row.children)) if value)


def view_text(view: InfoView) -> str:
    return "\n".join(value for value in (view.title, view.subtitle,
        *(row_text(row) for row in view.rows), *view.footer) if value)


def info_text(views: tuple[InfoView, ...]) -> str:
    return "\n\n".join(view_text(view) for view in views)
