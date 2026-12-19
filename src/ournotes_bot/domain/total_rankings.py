# L3
# Input: Normalized total-ranking values captured by an explicit source adapter.
# Output: Independent same-position total scores and public player identities.
# Pos: Domain / Total rankings; see sources/L2-2.md.
# Effects: None; no source, storage or platform imports.
from dataclasses import dataclass, field, replace


ARCHIVE_UNVERIFIED_WINDOW = '已有历史缺少可核对的完整活动时间'


def archive_join_issue(songs, total, *, sampled=True):
    """Song-only storage can cover a subset. Two full indices must have identical events."""
    if songs.server != total.server or songs.event_id != total.event_id:
        return '单曲榜与综合榜的区服或活动 ID 不同'
    # Compare like-for-like windows before catalog enrichment can supply missing dates.
    windows = (((songs.start_ms, songs.end_ms), (total.start_ms, total.end_ms)),
               ((songs.api_start_ms, songs.api_end_ms), (total.api_start_ms, total.api_end_ms)))
    verified_window = False
    for left, right in windows:
        if any(a != b for a, b in zip(left, right) if a is not None and b is not None):
            return '单曲榜与综合榜保存的活动时间不同'
        if None not in left and left == right and left[0] < left[1]:
            verified_window = True
    if (songs.total_ranking_enabled is not None and total.total_ranking_enabled is not None
            and songs.total_ranking_enabled != total.total_ranking_enabled):
        return '单曲榜与综合榜保存的总榜开放状态不同'
    # A legacy song archive may have captured only some of the full event's challenges.
    known = {(song.challenge_id, song.music_id) for song in total.songs}
    recorded = {(song.challenge_id, song.music_id) for song in songs.songs}
    if not recorded.issubset(known) or not sampled and recorded != known:
        return '单曲榜与综合榜保存的挑战曲关联不同'
    return '' if verified_window else ARCHIVE_UNVERIFIED_WINDOW


def matches_public_archive(saved, remote):
    # A published event window may validate either saved representation, but is never
    # written back into the saved event. Partial known challenge mappings are allowed.
    if (remote.source != 'haneoka' or type(remote.start_ms) is not int or type(remote.end_ms) is not int
            or not 0 < remote.start_ms < remote.end_ms):
        return False
    canonical = replace(remote, api_start_ms=remote.start_ms, api_end_ms=remote.end_ms)
    return archive_join_issue(saved, canonical) in ('', ARCHIVE_UNVERIFIED_WINDOW)


@dataclass(frozen=True)
class TotalHistorySelection:
    """A single timestamp's requested scores only. Never a writable board or player record."""
    scores: tuple[int | None, ...]
    fetched_ms: int | None
    status: str
    source = 'haneoka_archive'
    quality = 'history'
    display_ranks = notes = ()
    server_ms = received_ms = None

    def score(self, rank):
        return self.scores[rank-1] if 1 <= rank <= len(self.scores) else None

    def player_id(self, rank):
        return None

    player_name = player_detail = player_id


@dataclass(frozen=True)
class TotalRankingSnapshot:
    event_key: str
    source: str
    scores: tuple[int | None, ...]
    fetched_ms: int
    server_ms: int
    received_ms: int = 0
    player_ids: tuple[str | None, ...] = ()
    player_names: tuple[str | None, ...] = ()
    stale: bool = False
    contract: str = 'taki:total-ranking/1'
    quality: str = 'valid'
    status: str = '综合榜当前观测'
    notes: tuple[str, ...] = ()
    observed_scores: tuple[int | None, ...] | None = None
    http_date_ms: int | None = None
    snapshot_id: str | None = field(default=None, kw_only=True)
    source_read_ms: int | None = field(default=None, kw_only=True)
    player_details: tuple[dict | None, ...] = ()
    display_ranks: tuple[int | None, ...] = ()
    # In-process presentation metadata from this same official snapshot, never stored.
    ranking_profiles: tuple[tuple[str, ...], ...] = field(default=(), kw_only=True, repr=False, compare=False)

    def score(self, rank):
        return self.scores[rank-1] if 1 <= rank <= len(self.scores) else None

    def player_id(self, rank):
        return self.player_ids[rank-1] if self.score(rank) is not None and rank <= len(self.player_ids) else None

    def player_name(self, rank):
        return self.player_names[rank-1] if self.score(rank) is not None and rank <= len(self.player_names) else None

    def player_detail(self, rank):
        return self.player_details[rank-1] if self.score(rank) is not None and rank <= len(self.player_details) else None
