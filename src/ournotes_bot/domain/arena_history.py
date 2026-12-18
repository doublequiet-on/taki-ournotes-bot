# L3
# Input: Validated Arena observations in epoch milliseconds.
# Output: Immutable table rows and measured series without player identifiers.
# Pos: Domain / Arena standings and history.
# Effects: None.
from dataclasses import dataclass, field


# Haneoka's cutoffs[].scores follows displayed ranks, not row offsets.
ARENA_HISTORY_RANKS = (1, 10, 50, 100)


@dataclass(frozen=True, repr=False)
class ArenaPlayer:
    """Same-row public display data only. Never stored in ArenaHistory."""
    profile_id: str | None
    level: int | None
    power: int | None
    avatar: str
    rarity: int | None
    attribute: str
    thumbnails: tuple[str, ...]
    cards: tuple[dict, ...] = ()
    favorite: dict | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class ArenaRow:
    position: int
    rank: int | None = None
    name: str | None = None
    ap: int | None = None
    observed_ms: int | None = None
    state: str = "unavailable"
    delta_1h: int | None = None
    delta_24h: int | None = None
    gap: int | None = None
    start_ap: int | None = None
    net: int | None = None
    net_rank: int | None = None
    entry: str | None = None


@dataclass(frozen=True)
class Point:
    observed_ms: int
    ap: int
    break_before: bool
    elapsed_ms: int


@dataclass(frozen=True)
class Trend:
    kind: str
    position: int
    season_id: int
    start_ms: int | None
    end_ms: int | None
    points: tuple[Point, ...]

    @property
    def has_history(self) -> bool:
        return len(self.points) > 1


@dataclass(frozen=True)
class SeasonComparison:
    season_id: int
    start_ms: int
    end_ms: int
    same_ms: int | None
    same_ap: int | None
    gap: int | None
    last_ms: int | None
    last_ap: int | None


@dataclass(frozen=True)
class ArenaResult:
    view: str
    region: str
    band: int
    season_id: int
    status: str
    rows: tuple[ArenaRow, ...] = ()
    trends: tuple[Trend, ...] = ()
    comparisons: tuple[SeasonComparison, ...] = ()
    start_ms: int | None = None
    end_ms: int | None = None
    target: int | None = None
    errors: tuple[tuple[int, str], ...] = ()
    archive_ranks: tuple[int, ...] = ()
    archive_errors: tuple[tuple[int, str], ...] = ()
    unmatched_ranks: tuple[int, ...] = ()
    disputed_ranks: tuple[int, ...] = ()


@dataclass(frozen=True)
class ArenaSlot:
    row: ArenaRow
    profile: str | None = field(repr=False)
    cards: tuple[tuple[int, int | None, int | None], ...] = field(default=(), repr=False, compare=False)

    @property
    def score(self):
        # Haneoka also uses zero for absent protocol fields.
        return self.row.ap if self.row.state == "value" else None


@dataclass(frozen=True)
class ArenaPage:
    season_id: int
    first: int
    observed_ms: int
    snapshot_id: str | None
    slots: tuple[ArenaSlot, ...]
