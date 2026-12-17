# L3: Verified guide facts. All stored dates are original catalog milliseconds.
from dataclasses import dataclass

from .activity_infographic import exact_id, nonnegative, source_date, source_name
from .info_catalog import ACTIVITY_ATTRIBUTES, TRIAL_EVENT

SR_MEMBER_TICKET = 57
ITEM, MEMBER, SUPPORT, STAMP, STICKER = 1, 2, 3, 9, 17
KINDS = {ITEM: 'Item', MEMBER: 'MemberCard', SUPPORT: 'SupportCard', STAMP: 'Stamp', STICKER: 'Sticker'}
FIXED = 'MasterEventAchievementReward'
LOOP = 'MasterEventAchievementLoopReward'


def positive(value):
    if not nonnegative(value):
        raise ValueError('expected positive guide value')
    return value


@dataclass(frozen=True)
class Window:
    scope: str
    id: str
    start_ms: int
    end_ms: int

    def active(self, now_ms):
        return self.start_ms <= now_ms <= self.end_ms


def window(scope, row):
    start, end = source_date(row['startAt']), source_date(row['endAt'])
    if type(start) is not int or type(end) is not int or not 0 < start < end < 10**14:
        raise ValueError('invalid guide dates')
    return Window(scope, exact_id(row['id']), start, end)


@dataclass(frozen=True)
class Reward:
    kind: str
    resource_type: int
    id: int
    count: int
    name: str
    image: str


def reward(row):
    kind = KINDS[positive(row['resourceType'])]
    if row['kind'] != kind:
        raise ValueError('guide resource type mismatch')
    return Reward(kind, row['resourceType'], positive(row['resourceId']), positive(row['count']),
                  source_name(row['name']), row.get('image') or '')


@dataclass(frozen=True)
class Tiers:
    reward: Reward
    thresholds: tuple[int, ...]

    @property
    def total(self):
        return self.reward.count * len(self.thresholds)


@dataclass(frozen=True)
class Repeat:
    reward: Reward
    first_pt: int
    interval_pt: int


@dataclass(frozen=True)
class Milestones:
    targets: tuple[Tiers, ...]
    remaining: tuple[Tiers, ...]
    loops: tuple[Repeat, ...]


def milestones(event, tables):
    grouped, loops = {}, []
    for table in (FIXED, LOOP):
        expected = {}
        for row in tables[table]:
            if row['eventId'] != int(event['id']) or row['sourceTable'] != table or not row['rewardIds']:
                raise ValueError('foreign or empty achievement')
            for ident in row['rewardIds']:
                slot = (positive(row['id']), positive(ident))
                if slot in expected:
                    raise ValueError('duplicate achievement reference')
                expected[slot] = row
        for row in event['rewards']:
            if row['sourceTable'] != table:
                continue
            raw, ref = row['raw'], row['resourceRaw']
            item = reward(row['reward'])
            slot = positive(row['sourceId']), positive(row['rewardId'])
            reference = expected.pop(slot, None)
            if (not reference or any(reference[k[1:]] != value for k, value in raw.items())
                    or raw['_id'] != slot[0] or raw['_eventId'] != int(event['id'])
                    or slot[1] not in raw['_rewardIds'] or slot[1] != ref['_id']
                    or (item.resource_type, item.id, item.count) !=
                    (ref['_resourceType'], ref['_resourceId'], ref['_resourceCount'])
                    or (item.resource_type, item.id, item.count) !=
                    (row['resourceType'], row['resourceId'], row['resourceCount'])):
                raise ValueError('unmatched achievement reward')
            if table == LOOP:
                interval = positive(raw['_loopEventPoint'])
                loops.append(Repeat(item, nonnegative(raw['_loopStartEventPoint']) + interval, interval))
            else:
                points = positive(raw['_eventPoint'])
                grouped.setdefault(item, []).append(points)
        if expected:
            raise ValueError('incomplete achievements')
    targets, remaining = [], []
    for item, levels in grouped.items():
        target = item.resource_type in (MEMBER, STAMP) or (
            item.resource_type == ITEM and item.id in (1, SR_MEMBER_TICKET))
        (targets if target else remaining).append(Tiers(item, tuple(sorted(levels))))
    return Milestones(tuple(targets), tuple(remaining), tuple(loops))


@dataclass(frozen=True)
class Product:
    id: str
    reward: Reward
    cost: int
    limit: int

    @property
    def subtotal(self):
        return self.cost * self.limit


@dataclass(frozen=True)
class Shop:
    period: Window
    currency: Reward
    products: tuple[Product, ...]
    support_targets: tuple[Tiers, ...]

    @property
    def total_cost(self):
        return sum(row.subtotal for row in self.products)


def limited_shop(exchange, event):
    period = window('exchange', exchange)
    currency = reward(exchange['currency'])
    if (period.start_ms != source_date(event['startAt']) or currency != reward(event['eventItem'])):
        raise ValueError('badge exchange mismatch')
    products, supports = {}, {}
    for row in exchange['products']:
        limit = nonnegative(row['limit'])
        if not limit:
            continue
        key = exact_id(row['id'])
        if (key in products or row['paymentSteps'] or row['paymentStepResourceCounts']
                or row['resetType'] != 1 or source_date(row['startAt']) not in (0, period.start_ms)
                or source_date(row['endAt']) not in (0, period.end_ms)):
            raise ValueError('ambiguous limited product')
        item = reward(row['reward'])
        product = Product(key, item, positive(row['cost']), limit)
        products[key] = product
        if item.resource_type == SUPPORT:
            if item.count != 1 or limit > 100:
                raise ValueError('unsupported support bundle')
            supports.setdefault(item, []).append(product)
    targets = []
    for item, rows in supports.items():
        costs, total = [], 0
        for product in sorted(rows, key=lambda p: p.cost):
            for _ in range(product.limit):
                total += product.cost
                costs.append(total)
        targets.append(Tiers(item, tuple(costs)))
    return Shop(period, currency, tuple(products.values()), tuple(targets))


@dataclass(frozen=True)
class Bonus:
    card_type: int
    target: str
    id: int
    name: str
    image: str
    points: float | None
    item: float | None
    power: float | None


def bonus_levels(effects):
    values = {}
    allowed = {MEMBER: (0, 2), SUPPORT: (1, 2)}
    for effect in effects:
        resource, kind = positive(effect['resourceTypeConstraint']), nonnegative(effect['bonusType'])
        raw, ranks = effect['raw'], effect['perRank']
        if (kind not in allowed[resource] or len(ranks) != 5 or len(effect['targets']) != 1):
            raise ValueError('unknown guide bonus')
        target, ref = next(iter(effect['targets'].items()))
        field = {'memberCard': '_memberCardId', 'supportCard': '_supportCardId',
                 'band': '_bandId', 'attribute': '_cardType'}[target]
        ident = positive(raw[field])
        if target in ('memberCard', 'supportCard'):
            if (target != ('memberCard' if resource == MEMBER else 'supportCard')
                    or ref['resourceId'] != ident or ref['resourceType'] != resource):
                raise ValueError('foreign bonus card')
        elif target == 'attribute' and ident not in ACTIVITY_ATTRIBUTES:
            raise ValueError('unknown attribute')
        key = resource, target, ident, source_name(ref['name']), ref['image']
        group = values.setdefault(key, {})
        if kind in group or [row['rank'] for row in ranks] != [1, 2, 3, 4, 5]:
            raise ValueError('duplicate or incomplete bonus')
        group[kind] = (nonnegative(ranks[0]['value']) / 100, nonnegative(ranks[-1]['value']) / 100)
    return tuple(tuple(Bonus(*key, *(v[k][i] if k in v else None for k in range(3))) for i in (0, 1))
                 for key, v in values.items())


def max_bonuses(effects):
    return tuple(last for _first, last in bonus_levels(effects))


def guide_achievements(event):
    """Aggregate repeat drops of the same item even when the quantity changes.

    Read public event detail independently of the optional scoring master so
    that scoreless previews still have cumulative PT and badge milestones.
    """
    grouped, loops = {}, []
    for row in event['rewards']:
        if row['sourceTable'] not in (FIXED, LOOP):
            continue
        item, raw = row['reward'], row['raw']
        if raw['_eventId'] != int(event['id']):
            raise ValueError('foreign activity achievement')
        if row['sourceTable'] == LOOP:
            start, step = nonnegative(raw['_loopStartEventPoint']), positive(raw['_loopEventPoint'])
            loops.append(Repeat(reward(item), start + step, step))
            continue
        key = positive(item['resourceType']), positive(item['resourceId'])
        _, awards = grouped.setdefault(key, (item, []))
        awards.append((positive(raw['_eventPoint']), positive(item['count'])))
    targets = []
    for item, awards in grouped.values():
        count = sum(n for _, n in awards)
        is_card = item['resourceType'] in (MEMBER, SUPPORT)
        if is_card and count > 100:
            raise ValueError('activity card count limit')
        levels = tuple(sorted(pt for pt, n in awards for _ in range(n if is_card else 1)))
        targets.append((item, count, levels))
    return tuple(targets), tuple(loops)


@dataclass(frozen=True)
class Rate:
    consumed: int
    points: int
    rewards: int


def rates(rows):
    result = {}
    for row in rows:
        cost = positive(row['consumed'])
        if cost in result:
            raise ValueError('ambiguous boost rate')
        result[cost] = Rate(cost, positive(row['pointRate']), positive(row['rewardRate']))
    if not result:
        raise ValueError('missing boost rates')
    return tuple(result[k] for k in sorted(result))


@dataclass(frozen=True)
class Track:
    id: int
    title: str
    image: str
    attribute: int
    levels: tuple[int, ...]


def guide_tracks(master, event):
    trial = event['eventType'] == TRIAL_EVENT
    rows = master['trialMusic'] if trial else master['challengeMusicTable']['rows']
    tracks = {}
    for row in rows:
        if row['eventId'] != int(event['id']):
            continue
        ident, attr = positive(row['liveMusicId']), positive(row['musicType'])
        song = master['songs'][str(ident)]
        title = source_name(song['musicTitle'])
        if ident in tracks or song['musicId'] != ident or not title or attr not in ACTIVITY_ATTRIBUTES:
            raise ValueError('ambiguous guide song')
        levels = {}
        for level in song['difficulty']:
            index, value = nonnegative(level['difficulty']), level['playLevel']
            if (index in levels or level['scoreId'] != ident * 100 + index
                    or type(value) is not int or not 1 <= value <= 99):
                raise ValueError('invalid chart level')
            levels[index] = value
        tracks[ident] = Track(ident, title, song.get('jacketThumbUrl') or song['jacketUrl'],
                              attr, tuple(levels[i] for i in range(4)))
    if not tracks:
        raise ValueError('missing guide songs')
    return tuple(tracks.values())


@dataclass(frozen=True)
class Simulation:
    member_count: int
    support_count: int
    characters: int
    character_rank: int
    instrument_level: int
    tgw_level: int
    music_memory: int
    character_memory: int
    difficulty: str = 'EXPERT'
    max_training: bool = True


@dataclass(frozen=True)
class SimulatedScore:
    song_id: int
    expert: int
    simulated_score: int
    proven: bool
    skill_positions: tuple[int, ...]


@dataclass(frozen=True)
class Formation:
    members: tuple[int, ...]
    supports: tuple[int, ...]
    songs: tuple[SimulatedScore, ...]
    leader_position: int = 1


def formations(scores, tracks):
    if not scores:
        return ()
    groups = {}
    by_song = {row['songId']: row for row in scores}
    if len(by_song) != len(scores) or by_song.keys() != {song.id for song in tracks}:
        raise ValueError('incomplete guide simulations')
    for track in tracks:
        row = by_song[track.id]
        members, supports = tuple(row['members']), tuple(row['snaps'])
        positions = tuple(members.index(key) + 1 for key in row['order'])
        if (sorted(positions) != [1, 2, 3, 4, 5] or type(row['proven']) is not bool
                or len(members) != 5 or len(supports) != 5 or len(set(supports)) != 5):
            raise ValueError('invalid skill order')
        result = SimulatedScore(track.id, track.levels[3], positive(row['score']), row['proven'], positions)
        groups.setdefault((members, supports), []).append(result)
    return tuple(Formation(tuple(int(key[1:]) for key in members), tuple(int(key[1:]) for key in supports),
                           tuple(songs)) for (members, supports), songs in groups.items())
