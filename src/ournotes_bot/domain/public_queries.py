# L3
# Input: Explicit public query arguments and captured JSON facts.
# Output: Immutable requests and source snapshots; shared source/query failures.
# Pos: Domain / public Arena queries.
# Effects: None.
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .query_dates import DateFilter


def arena_catalog(saved, server, release, source_id):
    """A season and its card art and level curves must share the same resource release."""
    identity = (saved or {}).get('identities', {}).get(server, {})
    if not release or identity.get('releaseId') != release or source_id and identity.get('sourceId') != source_id:
        return None
    return saved


class PublicQueryError(ValueError):
    def __init__(self, status, message, retry_after=None):
        super().__init__(message)
        self.status, self.retry_after = status, retry_after


@dataclass(frozen=True)
class ArenaRequest:
    region: str = 'jp'
    band: int | None = None
    mode: str = '总览'
    season: int | None = None
    first: int = 1
    last: int = 20
    positions: tuple[int, ...] = ()
    numeric_only: bool = False
    view: str = 'overview'
    target: int | None = None
    duration_ms: int = 3_600_000
    period: tuple[int, ...] = ()
    season_ranges: tuple[tuple[int, int], ...] = ()
    dates: 'DateFilter | None' = None


@dataclass(frozen=True)
class PublicSnapshot:
    """JSON bytes keep source facts immutable across cache and rendering users."""
    body: bytes
    fetched_at: float
    resource: str
    release: str = ''
    provider: str | None = None
    game_region: str | None = None
    observed_ms: int | None = None
    server_ms: int | None = None
    snapshot_id: str | None = None
    normalization_version: str = 'public/2'
    freshness: str = 'unknown'
    age_seconds: float | None = None
    resource_server: str | None = None
    source_id: str | None = None
    source: str = 'haneoka'
    time_kind: str = 'unknown'
