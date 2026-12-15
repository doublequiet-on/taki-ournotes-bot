# L3: Join approved offline JP trial tables to the public release and its own activity.
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from ...domain.activity_infographic import exact_id, nonnegative, source_name
from ...domain.activity_guide import FIXED, LOOP, ITEM, STICKER, Reward, Tiers, Window, positive, window
from ..json_validation import decode_json

# MasterTryMission mission type, column and team-builder objective name.
COLUMNS = {99: (1, 'score'), 156: (2, 'life'), 157: (3, 'judgement'),
           158: (4, 'combo'), 77: (4, 'combo'), 123: (5, 'gekiso-score'),
           160: (6, 'just'), 161: (7, 'gekiso-combo'), 162: (8, 'luck')}
JUDGEMENTS = {4: (2, 'BAD'), 3: (3, 'GOOD')}
DIFFICULTIES = ('EASY', 'NORMAL', 'HARD', 'EXPERT')


@dataclass(frozen=True)
class Goal:
    id: int
    kind: str
    mode: str
    minimum_difficulty: str | None
    minimum_level: int
    band_id: int
    band_name: str
    music_type: int
    assist_disallowed: bool
    target: int
    judgement_or_worse_at_most: str | None
    full_combo: bool
    single_section: bool
    points: int
    badges: int


@dataclass(frozen=True)
class Level:
    level: int
    ex: bool
    number: int
    live: tuple[Goal, ...]
    gekiso: tuple[Goal, ...]


@dataclass(frozen=True)
class Payout:
    ex: bool
    levels: tuple[int, ...]
    objectives: tuple[str, ...]
    points_each: int
    badges_each: int


@dataclass(frozen=True)
class Ticket:
    pool: Window
    use: Window
    price: int
    draws: int
    level_tiers: tuple[Tiers, ...]
    score_tiers: tuple[Tiers, ...]

    @property
    def total(self):
        return sum(row.total for row in self.level_tiers + self.score_tiers)


@dataclass(frozen=True)
class Trial:
    revision: str
    resource_version: str
    levels: tuple[Level, ...]
    unlock_all_at: int
    payouts: tuple[Payout, ...]
    level_rewards: tuple[Tiers, ...]
    personal_rewards: tuple[Tiers, ...]
    tickets: tuple[Ticket, ...]
    minimum_clear_life: int = 1
    zero_boost_allowed: bool = True
    personal_score_rule: str = 'sum_of_each_track_best'
    gekiso_modes: tuple[str, ...] = ('激奏演出', '激奏舞台')

    def totals(self, ex=None):
        rows = [g for level in self.levels if ex is None or level.ex is ex for g in level.live + level.gekiso]
        return len(rows), sum(g.points for g in rows), sum(g.badges for g in rows)


def _index(rows):
    indexed = {}
    for row in rows:
        key = positive(row['_id'])
        if key in indexed:
            raise ValueError('duplicate trial reference')
        indexed[key] = row
    return indexed


def _snapshot(data, snapshot, fetch):
    raw, digest = snapshot
    if not isinstance(raw, bytes) or len(raw) > 4_000_000 or sha256(raw).hexdigest() != digest:
        raise ValueError('trial snapshot checksum mismatch')
    doc = decode_json(raw)
    if doc['identity'] != data.identity or doc['region'] != 'jp' or not doc['resourceVersion'] or not doc['revision']:
        raise ValueError('unverified trial snapshot')
    proof = fetch('provenance')
    if (proof['server'] != doc['region'] or proof['sourceId'] != data.identity['sourceId']
            or proof['master']['rowCount'] != doc['rows']):
        raise ValueError('foreign trial release')
    tables = doc['tables']
    for key, rows in tables.items():
        if not isinstance(rows, list) or len(rows) != proof['master']['tableRows'][key]:
            raise ValueError('trial table size mismatch')
    period = window('event', data.event)
    event = _index(tables['MasterEvent'])[int(period.id)]

    def millis(value):
        local = datetime.strptime(value, '%Y/%m/%d %H:%M:%S')
        return int(local.replace(tzinfo=timezone(timedelta(hours=9))).timestamp()) * 1000

    if (event['_eventType'] != data.event['eventType'] or event['_musicId'] != data.event['musicId']
            or event['_eventItemId'] != data.event['eventItem']['resourceId']
            or millis(event['_startAt']) != period.start_ms or millis(event['_endAt']) != period.end_ms
            or any(event[key] is not True for key in (
                '_isRankingDisabled', '_isMusicRankingDisabled', '_isTotalMusicRankingDisabled'))):
        raise ValueError('trial event identity mismatch')
    tracks = [(row['_id'], row['_liveMusicId'], row['_liveMusicType'])
              for row in tables['MasterTryMusic'] if row['_eventId'] == event['_id']]
    if not tracks or tracks != [(row['id'], row['liveMusicId'], row['musicType'])
                                for row in data.master['trialMusic'] if row['eventId'] == event['_id']]:
        raise ValueError('trial song identity mismatch')
    return doc


def _goal(raw, row, master, rewards, currency):
    mission = positive(raw['_missionType'])
    column, kind = COLUMNS[mission]
    objective = {'kind': kind, 'target': nonnegative(raw['_achievementCount'])}
    judgement = None
    if kind == 'judgement':
        objective['judgement'], judgement = JUDGEMENTS[positive(raw['_notesJudgement'])]
    elif raw['_notesJudgement'] != 0:
        raise ValueError('unexpected judgement restriction')
    if mission == 77:
        objective['fullCombo'] = True
    if (type(raw['_isTryMusicOnly']) is not bool or type(raw['_useMusicDifficulty']) is not bool
            or type(raw['_isAssistDisallowed']) is not bool or raw['_value'] != 0):
        raise ValueError('unknown trial condition')
    mode = 'trial' if raw['_isTryMusicOnly'] else 'gekiso' if column > 4 else 'live'
    band, difficulty = nonnegative(raw['_bandId']), nonnegative(raw['_musicDifficulty'])
    minimum = DIFFICULTIES[difficulty] if raw['_useMusicDifficulty'] else None
    if (raw['_tryType'] != column or (column > 4 and raw['_isTryMusicOnly'])
            or (mission == 77 and objective['target'] != 1) or row['level'] != raw['_level'] or row['ex'] is not raw['_isEx']
            or row['mode'] != mode or row['objective'] != objective or row['bandId'] != band
            or row['musicType'] != nonnegative(raw['_liveMusicType'])
            or row['minimumDifficulty'] != difficulty or (not minimum and difficulty)
            or row['minimumLevel'] != nonnegative(raw['_musicLevel'])):
        raise ValueError('trial objective mismatch')
    band_ref = master['bands'][str(band)] if band else None
    band_name = source_name(band_ref['bandName']) if band else ''
    if band and (not band_name or band_ref['bandId'] != band):
        raise ValueError('unknown trial band')
    ids = raw['_missionRewardIds']
    if not ids or len(set(ids)) != len(ids):
        raise ValueError('ambiguous mission rewards')
    badges = 0
    for key in ids:
        item = rewards[positive(key)]
        if (item['_resourceType'], item['_resourceId']) != (currency.resource_type, currency.id):
            raise ValueError('wrong mission currency')
        badges += positive(item['_resourceCount'])
    return column, Goal(row['id'], kind, mode, minimum, row['minimumLevel'], band, band_name,
                        row['musicType'], raw['_isAssistDisallowed'], objective['target'], judgement,
                        mission == 77, column >= 6, positive(raw['_rewardEventPoint']), badges)


def _levels(data, tables, currency):
    event_id = int(data.event['id'])
    rewards = _index(tables['MasterMissionReward'])
    missions = _index(row for row in tables['MasterTryMission'] if row['_eventId'] == event_id)
    cells = {}
    normal, extra = set(), set()
    for row in data.master['trialMissions']:
        if row['eventId'] != event_id:
            continue
        key, level = positive(row['id']), positive(row['level'])
        column, goal = _goal(missions.pop(key), row, data.master, rewards, currency)
        if type(row['ex']) is not bool or (level, column) in cells:
            raise ValueError('ambiguous trial cell')
        cells[level, column] = goal
        (extra if row['ex'] else normal).add(level)
    if (missions or not normal or not extra or normal & extra or max(normal) >= min(extra)
            or len(cells) != 8 * max(extra)):
        raise ValueError('incomplete trial levels')
    levels, payouts = [], defaultdict(list)
    for n in range(1, max(extra) + 1):
        goals = tuple(cells[n, i] for i in range(1, 9))
        ex = n in extra
        number = n - max(normal) if ex else n
        levels.append(Level(n, ex, number, goals[:4], goals[4:]))
        amounts = defaultdict(list)
        for goal in goals:
            amounts[goal.points, goal.badges].append(goal.kind)
        for (points, badges), kinds in amounts.items():
            payouts[ex, tuple(kinds), points, badges].append(number)
    return tuple(levels), max(normal), tuple(
        Payout(ex, tuple(nums), kinds, pts, badges) for (ex, kinds, pts, badges), nums in payouts.items())


def _tiers(rows, key, rewards, items, fetch):
    groups, seen = defaultdict(list), set()
    for row in rows:
        threshold = positive(row[key])
        ids = row['_rewardIds']
        if threshold in seen or not ids or len(set(ids)) != len(ids):
            raise ValueError('invalid trial threshold')
        seen.add(threshold)
        for ref in ids:
            raw = rewards[positive(ref)]
            resource, ident = positive(raw['_resourceType']), positive(raw['_resourceId'])
            if resource == STICKER and (resource, ident) not in items:
                sticker = fetch('stickers/' + str(ident))
                if (sticker['stickerId'] != ident or sticker['sourceTable'] != 'MasterDegree'
                        or sticker['degreeType'] != 4 or not sticker['image']):
                    raise ValueError('unverified trial sticker')
                items[resource, ident] = Reward('Sticker', resource, ident, 1,
                                                source_name(sticker['name']), sticker['image'])
            if (resource, ident) not in items:
                raise ValueError('unresolved trial reward')
            item = replace(items[resource, ident], count=positive(raw['_resourceCount']))
            groups[item].append(threshold)
    if not seen:
        raise ValueError('missing trial reward table')
    return tuple(Tiers(item, tuple(sorted(values))) for item, values in groups.items()), seen


def _pools(event, fetch, items, needed):
    linked = event['recruitments']
    if not linked or not needed:
        return {}
    entries = fetch('gacha')['entries']
    pools = {}
    for link in linked:
        key = exact_id(link['id'])
        entry = entries[key]
        if entry['category'] != 'ticket':
            continue
        pool = fetch('gacha/' + key)
        dates = window('gacha', pool)
        if (dates != window('gacha', link) or dates != window('gacha', entry)
                or pool['category'] != 'ticket' or link['relation'] != 'event-bonus-pickup'):
            raise ValueError('foreign ticket pool')
        ticket = pool['ticketItem']
        ident = positive(ticket['id'])
        if ident not in needed:
            continue
        if ident in pools or (ITEM, ident) in items:
            raise ValueError('ambiguous ticket identity')
        choices = [row for row in pool['drawOptions'] if row['drawCount'] == 10
                   and row['currencyImage'] == ticket['image'] and row['currency'] == ticket['name']
                   and not row['firstPrice'] and not row['monthlyPassIds']]
        if len(choices) != 1:
            raise ValueError('unverified ticket draw')
        pools[ident] = (dates, replace(dates, scope='ticket', id=str(ident)),
                        positive(choices[0]['price']), positive(choices[0]['drawCount']))
        items[ITEM, ident] = Reward('Item', ITEM, ident, 1, source_name(ticket['name']), ticket['image'])
    return pools


def trial_guide(data, snapshot, shop, milestones, fetch):
    doc = _snapshot(data, snapshot, fetch)
    tables = doc['tables']
    levels, unlock, payouts = _levels(data, tables, shop.currency)
    items = {(r.reward.resource_type, r.reward.id): r.reward
             for r in shop.products + milestones.targets + milestones.remaining}
    rewards = _index(tables['MasterReward'])
    for row in data.event['rewards']:
        if row['sourceTable'] in (FIXED, LOOP) and row['resourceRaw'] != rewards[row['rewardId']]:
            raise ValueError('mismatched trial reward reference')

    def rows(table):
        return tuple(_index(row for row in tables[table] if row['_eventId'] == int(data.event['id'])).values())

    level_rows, score_rows = rows('MasterTryLevelReward'), rows('MasterTryMusicTotalScoreReward')
    needed = {rewards[key]['_resourceId'] for row in level_rows + score_rows for key in row['_rewardIds']
              if rewards[key]['_resourceType'] == ITEM}
    pools = _pools(data.event, fetch, items, needed)
    by_level, achieved = _tiers(level_rows, '_level', rewards, items, fetch)
    if achieved != {row.level for row in levels}:
        raise ValueError('incomplete trial level rewards')
    personal, _ = _tiers(score_rows, '_totalScore', rewards, items, fetch)
    tickets = []
    for ident, terms in pools.items():
        def matches(row):
            return row.reward.resource_type == ITEM and row.reward.id == ident
        first = tuple(filter(matches, by_level))
        second = tuple(filter(matches, personal))
        if first or second:
            tickets.append(Ticket(*terms, first, second))
            by_level = tuple(r for r in by_level if not matches(r))
            personal = tuple(r for r in personal if not matches(r))
    return Trial(doc['revision'], doc['resourceVersion'], levels, unlock, payouts, by_level, personal, tuple(tickets))
