# L3
# Input: Public ranking rows, verified observation times and displayed ranks.
# Output: Players keyed by public profile ID within a single board and instant.
# Pos: Domain / Personal ranking history.
# Effects: None.
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, repr=False)
class Entry:
    position: int | None
    rank: int | None
    score: int
    name: str | None
    detail: dict | None = None
    source_zero: bool = False

    def comparison_score(self, limit=None):
        if self.source_zero or (limit is not None and self.score > limit):
            return None
        return self.score


@dataclass(frozen=True, slots=True, repr=False)
class Frame:
    stamp: int
    rows: dict[str, Entry]
    complete: bool
    truncated: bool = False  # More archive pages were expected after this frame.
    legacy_archive: bool = False  # Isolated Haneoka legacy observation, not a verified final.


def player_detail(row):
    """Optional public roster fields; never expose opaque IDs or arbitrary URLs."""
    def value(v):
        return v if type(v) is int and 0 <= v < 2**53 else None
    fields = ('rankExp', 'favoriteMemberCardId', 'totalPower')
    detail = {k: value(row.get(k)) for k in fields}
    if detail['favoriteMemberCardId']==0:detail['favoriteMemberCardId']=None
    for key in ('favoriteMemberExp', 'favoriteMemberAwakeCount', 'favoriteMemberRank'):
        if key in row:
            number = value(row[key])
            if key != 'favoriteMemberExp' and number is not None and number > 5:
                number = None
            detail[key] = number
    cards = row.get('cards')
    detail['cards'] = []
    if isinstance(cards, list) and len(cards) <= 5:
        seen = set()
        for card in cards:
            if (not isinstance(card, dict) or type(card.get('slot')) is not int
                    or not 0 <= card['slot'] < 5 or card['slot'] in seen):
                detail['cards'] = []
                break
            seen.add(card['slot'])
            detail['cards'].append({k: value(card.get(k)) for k in
                ('slot', 'memberCardId', 'memberExp', 'memberAwakeCount', 'memberRank',
                 'supportCardId', 'supportExp', 'supportRank')})
        for card in detail['cards']:
            for key in ('memberAwakeCount','memberRank','supportRank'):
                if card[key] is not None and card[key]>5:card[key]=None
            for key in ('memberCardId','supportCardId'):
                if card[key]==0:card[key]=None
        detail['cards'].sort(key=lambda c: c['slot'])
    return detail


def project(stamp, board, *, players=None, details=False):
    """Keep whole-row evidence. Completeness is measured before filtering players."""
    rows, seen, duplicates = {}, set(), set()
    scores = board.observed_scores if board.observed_scores is not None else board.scores
    for index, (profile, score) in enumerate(zip(board.player_ids, scores)):
        if not profile or score is None:
            continue
        if profile in seen:
            duplicates.add(profile)
            rows.pop(profile, None)
            continue
        seen.add(profile)
        if players is not None and profile not in players:
            continue
        name = board.player_names[index] if index < len(board.player_names) else None
        rank = board.display_ranks[index] if index < len(board.display_ranks) else None
        if type(rank) is not int or not 1 <= rank <= index + 1:
            rank = None
        detail = board.player_details[index] if details and index < len(board.player_details) else None
        if detail and detail.get('profileId') not in (None, profile):
            detail = None
        states = getattr(board, 'value_states', ())
        zero = score == 0 and (board.source in ('haneoka', 'haneoka_archive')
                               or index < len(states) and states[index] == 'source_zero')
        rows[profile] = Entry(index + 1, rank, score, name, detail, source_zero=zero)
    return Frame(stamp, rows, len(seen) == 100 and not duplicates)
