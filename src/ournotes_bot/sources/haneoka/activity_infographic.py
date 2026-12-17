# L3: Fixed public JP/intl assets, event details, exchange and isolated Haneoka scoring.
from dataclasses import dataclass, field, replace
import gzip
from hashlib import sha256
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
from tempfile import TemporaryFile
import time
import zlib

from ...domain.activity_infographic import exact_id, exchange_summary, reward_summary, source_date, source_name
from ...domain.activity_guide import (
    ITEM, MEMBER, SR_MEMBER_TICKET, Bonus, Formation, Milestones, Rate, Shop, Simulation, Track, Window,
    formations, guide_tracks, limited_shop, max_bonuses, milestones, positive, rates, window,
)
from ...domain.info_catalog import ACTIVITY_ATTRIBUTES, CHALLENGE_EVENT, TRIAL_EVENT, activity_ranking_modes
from ...domain.query_cancellation import thread_cancel_event
from ...domain.regions import REGIONS
from ..activity_infographic_store import write_atomic
from ..errors import ChartDataError
from ..json_validation import decode_json
from .catalog_assets import asset_url, attribute_url
from .guide_extras import GuideExtras, guide_extras
from .chart_paths import chart_asset_url
from .identity import check_headers, release_identity
from .transport import ORIGIN, public_get
from .trial_guide import Trial, trial_guide
from .schedule_notices import notice_period

logger = logging.getLogger(__name__)

ENGINE_PATH = '/_astro/team-engine.C7al9AkY.wasm'
ENGINE_SHA256 = '8b4e442f534b61f930f79c36ebf0b68ae03fedb71db9d332fb491f9cb03fba38'
PREVIOUS_ENGINE_SHA256 = '423e0c7b6bf45731c16b162218ad8725bb4ad3d335311296dc23b2c43531cefa'
ENGINE_LIMIT = 16_000_000


def check_cancelled():
    flag = thread_cancel_event.get()
    if flag is not None and flag.is_set():
        raise ChartDataError('activity infographic interrupted')


@dataclass(frozen=True)
class InfographicData:
    event: dict
    exchange: dict | None
    scores: tuple
    master: dict | None
    identity: dict
    marks: dict
    inventory: tuple[int, int] = (0, 0)
    trial_tracks: dict[str, int] | None = None
    simulation: Simulation | None = None
    extras: GuideExtras = field(default_factory=GuideExtras)

    def image(self, path):
        if path and not path.startswith(f"/assets/{self.identity['server']}/"):
            raise ChartDataError('foreign activity artwork')
        return asset_url(path, self.identity['releaseId']) if path else ''

    def attribute(self, value):
        return attribute_url(self.marks, value, self.identity['releaseId'], self.identity['server'])


@dataclass(frozen=True)
class MemberExchange:
    id: str
    ticket_id: int
    member_ids: tuple[int, ...]
    price: int


def event_display_period(period: Window, event_type, title, server):
    """Use a verified notice for display without changing capture or scoring windows."""
    notice = notice_period(server, event_type, int(period.id), title,
                           period.start_ms / 1000, period.end_ms / 1000)
    if notice is None:
        return period
    return replace(period, start_ms=notice.start_at * 1000, end_ms=notice.end_at * 1000)


@dataclass(frozen=True)
class ActivityGuide:
    identity: dict
    period: Window
    title: str
    banner: str
    event_type: int
    rankings: tuple[str, ...] | None
    milestones: Milestones
    sr_exchange: MemberExchange | None
    shop: Shop
    tracks: tuple[Track, ...]
    live_rates: tuple[Rate, ...]
    cp_rates: tuple[Rate, ...]
    max_bonuses: tuple[Bonus, ...]
    trial: Trial | None
    simulation: Simulation | None
    formations: tuple[Formation, ...]
    timezone: str = 'Asia/Tokyo'

    @property
    def display_period(self) -> Window:
        return event_display_period(self.period, self.event_type, self.title, self.identity['server'])


def _member_exchange(shop):
    currency = shop['currency']
    members = []
    if (shop['id'] != '7' or currency['resourceType'] != ITEM or currency['resourceId'] != SR_MEMBER_TICKET
            or not shop['products']):
        raise ValueError('unmatched SR ticket exchange')
    for product in shop['products']:
        card = product['reward']
        if (product['cost'] != 1 or product['paymentSteps'] or product['paymentStepResourceCounts']
                or card['resourceType'] != MEMBER or card['rarity'] != 3 or card['count'] != 1
                or source_date(product['startAt']) != 0 or source_date(product['endAt']) != 0):
            raise ValueError('unsupported SR ticket offer')
        members.append(positive(card['resourceId']))
    if len(set(members)) != len(members):
        raise ValueError('duplicate SR member')
    return MemberExchange(shop['id'], currency['resourceId'], tuple(members), 1)


def _engine_file(directory, fetch):
    path = directory / (ENGINE_SHA256 + '.wasm')
    if path.is_file() and path.stat().st_size <= ENGINE_LIMIT and sha256(path.read_bytes()).hexdigest() == ENGINE_SHA256:
        return path
    try:
        raw, _ = fetch(ORIGIN + ENGINE_PATH, ENGINE_LIMIT, 60)
    except (ChartDataError, OSError):
        # A site update can retire a hashed URL. Only use a previously pinned
        # local binary on transport failure, never an unverified download.
        check_cancelled()
        previous = directory / (PREVIOUS_ENGINE_SHA256 + '.wasm')
        if (previous.is_file() and previous.stat().st_size <= ENGINE_LIMIT
                and sha256(previous.read_bytes()).hexdigest() == PREVIOUS_ENGINE_SHA256):
            logger.warning('Activity engine download unavailable, using verified previous engine')
            return previous
        raise
    if sha256(raw).hexdigest() != ENGINE_SHA256:
        raise ChartDataError('activity scoring engine checksum mismatch')
    write_atomic(path, raw)
    return path


def run_engine(input_data, directory, fetch=public_get):
    node = os.environ.get('OURNOTES_INFOGRAPHIC_NODE')
    release = Path(os.environ.get('OURNOTES_RELEASE_SOURCE', '')).parent.name
    if not node and os.name != 'nt' and re.fullmatch('[a-f0-9]{40}', release):
        managed = Path('/opt/taki-combinations') / release / 'bin/node'
        if managed.is_file():
            node = str(managed)
    node = node or shutil.which('node')
    if not node:
        raise ChartDataError('Node is required for activity scoring')
    binary = _engine_file(directory, fetch)
    script = Path(__file__).with_name('activity_infographic_engine.cjs')
    deadline = time.monotonic() + 180
    environment = {'SystemRoot': os.environ['SystemRoot']} if os.name == 'nt' and 'SystemRoot' in os.environ else {}
    with TemporaryFile(dir=directory) as stdin, TemporaryFile(dir=directory) as stdout:
        stdin.write(json.dumps(input_data, ensure_ascii=False).encode())
        stdin.seek(0)
        with subprocess.Popen([node, str(script), str(binary)], stdin=stdin, stdout=stdout,
                              stderr=subprocess.DEVNULL, env=environment, **(
                                  {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {})) as child:
            try:
                while child.poll() is None:
                    check_cancelled()
                    if time.monotonic() >= deadline:
                        raise ChartDataError('activity scoring timed out')
                    time.sleep(0.1)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
            if child.returncode != 0:
                raise ChartDataError('activity scoring failed')
        stdout.seek(0)
        raw = stdout.read(96_001)
    if len(raw) > 96_000:
        raise ChartDataError('activity scoring response too large')
    return decode_json(raw)


class ScoreUnavailable(ChartDataError):
    def __init__(self, preview):
        super().__init__('activity scores pending')
        self.preview = preview


class TrialScoreUnavailable(ScoreUnavailable):
    pass


def _verify_trial_effects(event, detail):
    effects = event.get('effects')
    groups = event.get('bonusRules')
    if (not isinstance(effects, list) or not effects or not isinstance(groups, dict)
            or not isinstance(detail.get('effects'), list) or groups.get('unknown')):
        raise ChartDataError('trial bonuses pending')
    by_id = {row['sourceId']: row for row in effects}
    if len(by_id) != len(effects) or len(effects) != len(detail['effects']):
        raise ChartDataError('ambiguous trial effects')
    kinds = ('points', 'items', 'power')
    rules = {}
    for kind in kinds:
        for rule in groups[kind]:
            if rule['kind'] != kind or rule['id'] in rules:
                raise ChartDataError('ambiguous trial bonus rule')
            rules[rule['id']] = rule
    for effect in detail['effects']:
        key, raw, kind = effect['sourceId'], effect['raw'], effect['bonusType']
        source, rule = by_id.pop(key, None), rules.pop(key, None)
        if (type(key) is not int or key <= 0 or not source or not rule
                or raw['_eventId'] != int(detail['id']) or raw['_id'] != key
                or type(kind) is not int or not 0 <= kind < len(kinds)
                or kind != raw['_eventBonusType'] or kinds[kind] != rule['kind']
                or effect['sourceTable'] != 'MasterEventEffect'
                or any(source.get(k) != v for k, v in effect.items() if k != 'raw')
                or any(source.get(k[1:]) != v for k, v in raw.items())
                or any(rule[k] != source[k] for k in ('resourceTypeConstraint', 'memberCardId',
                       'supportCardId', 'characterId', 'bandId', 'tagId'))
                or rule['attribute'] != source['cardType']):
            raise ChartDataError('trial bonus mismatch')
        ranks = effect['perRank']
        if (not ranks or rule['perRank'] != [{'rank': r['rank'], 'basisPoints': r['value']} for r in ranks]
                or any(r['rank'] != n or r['value'] != raw[f'_rank{n}EffectValue']
                       or r['percent'] != r['value'] / 100 for n, r in enumerate(ranks, 1))):
            raise ChartDataError('trial bonus ranks mismatch')
    if rules:
        raise ChartDataError('unexpected trial bonus rule')


def _trial_tracks(master, period, detail):
    events, rows, songs = master.get('events'), master.get('trialMusic'), master.get('songs')
    event = events.get(period.event_id) if isinstance(events, dict) else None
    if (not isinstance(event, dict) or event.get('id') != period.event_id
            or type(event.get('eventType')) is not int or event['eventType'] != 2
            or event.get('musicId') != detail.get('musicId')
            or source_date(event.get('startAt')) != period.start
            or source_date(event.get('endAt')) != period.end):
        raise ChartDataError('mismatched trial period')
    try:
        _verify_trial_effects(event, detail)
        for table in (master['challengeMusicTable']['rows'], master.get('crossServer', {}).get('challengeMusics', [])):
            if not isinstance(table, list) or any(str(row['eventId']) == period.event_id for row in table):
                raise ChartDataError('conflicting trial and challenge associations')
    except (KeyError, TypeError, AttributeError) as exc:
        raise ChartDataError('invalid trial master') from exc
    if not isinstance(rows, list) or not isinstance(songs, dict):
        raise ChartDataError('trial songs pending')
    tracks, associations = {}, set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get('eventId')) is not int:
            raise ChartDataError('invalid trial song association')
        if row.get('eventId') != int(period.event_id):
            continue
        key = row.get('id')
        if type(key) is not int or key <= 0 or key in associations:
            raise ChartDataError('invalid trial association ID')
        associations.add(key)
        music_id, attribute = row.get('liveMusicId'), row.get('musicType')
        if type(music_id) is not int or music_id <= 0 or str(music_id) in tracks:
            raise ChartDataError('invalid or duplicate trial song')
        song = songs.get(str(music_id))
        if (not isinstance(song, dict) or type(song.get('musicId')) is not int or song['musicId'] != music_id
                or not source_name(song.get('musicTitle'))):
            raise ChartDataError('trial song metadata pending')
        if type(attribute) is not int or attribute not in ACTIVITY_ATTRIBUTES:
            raise ChartDataError('invalid trial song attribute')
        start, end = row.get('startAt'), row.get('endAt')
        if (type(start) is not int or type(end) is not int or start < 0 or end < 0
                or start > min(period.end, int(time.time() * 1000))
                or end and end < max(start, period.start)):
            raise ChartDataError('trial song schedule pending')
        tracks[str(music_id)] = attribute
    if not tracks:
        raise ChartDataError('trial songs pending')
    return tracks


class InfographicSource:
    def __init__(self, directory, *, judged_times, fetch=public_get, solve=run_engine):
        self.judged_times = judged_times
        self.directory, self.fetch, self.solve = Path(directory), fetch, solve

    def _get(self, url, limit, identity=None):
        check_cancelled()
        raw, headers = self.fetch(ORIGIN + url, limit, 12)
        if identity:
            check_headers(headers, identity)
        return decode_json(raw), headers

    def _resource(self, resource, identity, limit=2_000_000):
        return self._get(f"/api/v1/servers/{identity['server']}/" + resource + '?release=' + identity['releaseId'], limit, identity)[0]

    def _shop(self, event, period, identity):
        currency = event.get('eventItem')
        if currency is None:
            return None
        if not isinstance(currency, dict):
            raise ChartDataError('invalid event badge currency')
        key = (currency.get('resourceType'), currency.get('resourceId'))
        listings = self._resource('exchange', identity)['entries']
        if len(listings) > 1000:
            raise ChartDataError('activity exchange collection too large')
        shops = []
        for row in listings.values():
            category = row.get('category') or []
            if (source_date(row.get('startAt')) != period.start
                    or not any(name in category for name in ('Event Exchange', 'Event Exchange Shop', 'イベント交換所'))):
                continue
            ident = exact_id(row['id'])
            shop = self._resource('exchange/' + ident, identity)
            candidate = shop.get('currency') or {}
            if (str(shop.get('id')) == ident and source_date(shop.get('startAt')) == period.start
                    and (candidate.get('resourceType'), candidate.get('resourceId')) == key):
                shops.append(shop)
        if len(shops) != 1 or not shops[0].get('products') or len(shops[0]['products']) > 120:
            raise ChartDataError('activity exchange pending or ambiguous')
        exchange_summary(shops[0])
        return shops[0]

    def _chart(self, master, song_id, identity):
        song = master['songs'][str(song_id)]
        levels = song.get('difficulty')
        if not isinstance(levels, list):
            raise ChartDataError('EXPERT chart pending')
        expert = [row for row in levels if isinstance(row, dict) and row.get('difficulty') == 3]
        number = f'{int(song_id) % 10000:04d}'
        if (len(expert) != 1 or song.get('musicId') != int(song_id)
                or expert[0].get('difficultyName') != 'expert'
                or expert[0].get('scoreId') != int(song_id) * 100 + 3
                or not str(expert[0].get('file')).endswith(f'/{number}/{number}_03.bytes')):
            raise ChartDataError('mismatched EXPERT chart')
        url = chart_asset_url(expert[0]['file'], identity['releaseId'], identity['server'])
        check_cancelled()
        # Transport retries already preserve the release used to score this activity.
        raw, headers = self.fetch(url, 2_000_000, 12)
        check_headers(headers, identity)
        if raw.startswith(b'\x1f\x8b'):
            try:
                with gzip.GzipFile(fileobj=BytesIO(raw)) as file:
                    raw = file.read(2_000_001)
            except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
                raise ChartDataError('invalid compressed EXPERT chart') from exc
        if len(raw) > 2_000_000:
            raise ChartDataError('challenge chart size limit')
        chart = decode_json(raw)
        score = chart.get('score') if isinstance(chart, dict) else None
        if (not isinstance(score, dict) or not isinstance(score.get('notes'), list)
                or not 0 < len(score['notes']) <= 20_000 or not isinstance(score.get('events'), dict)
                or not isinstance(chart.get('meta'), dict) or chart['meta'].get('version') != 100):
            raise ChartDataError('invalid EXPERT chart')
        try:
            times = self.judged_times(score)
        except (KeyError, TypeError, ValueError, ArithmeticError, IndexError, AttributeError, struct.error) as exc:
            raise ChartDataError('invalid EXPERT judgments') from exc
        if not times or len(times) != expert[0].get('noteCount'):
            raise ChartDataError('mismatched EXPERT judgments')
        return {'song': {'songId': int(song_id), 'difficulty': 3}, 'chart': chart}

    def capture(self, period, song_ids):
        try:
            data = self._capture(period, song_ids)
        except ScoreUnavailable as exc:
            exc.preview = replace(exc.preview, extras=guide_extras(exc.preview, self._resource, check_cancelled))
            raise
        return replace(data, extras=guide_extras(data, self._resource, check_cancelled))

    def _capture(self, period, song_ids):
        server = REGIONS[period.server].catalog
        version, headers = self._get(f'/api/v1/servers/{server}/release?projection=identity', 8192)
        identity = release_identity(version, server)
        check_headers(headers, identity)
        event = self._resource('events/' + exact_id(period.event_id), identity)
        if (not isinstance(event, dict) or event.get('id') != period.event_id
                or type(event.get('eventType')) is not int or source_date(event.get('startAt')) != period.start
                or source_date(event.get('endAt')) != period.end or not event.get('image')):
            raise ChartDataError('activity detail identity not ready')
        reward_summary(event)
        exchange = self._shop(event, period, identity)
        trial = event['eventType'] == TRIAL_EVENT
        if trial:
            if song_ids or event.get('musicRankingDisabled') is not True:
                raise ChartDataError('conflicting trial ranking')
        else:
            if event['eventType'] != CHALLENGE_EVENT or event.get('musicRankingDisabled') is True:
                return InfographicData(event, exchange, (), None, identity, {})
            if event.get('musicRankingDisabled') is not False or not song_ids:
                raise ChartDataError('challenge songs pending')
        url = f"/api/v1/team-builder/{server}?release={identity['releaseId']}&v=7"
        try:
            raw, headers = self.fetch(ORIGIN + url, 20_000_000, 60)
        except (ChartDataError, OSError) as exc:
            check_cancelled()
            raise ScoreUnavailable(InfographicData(event, exchange, (), None, identity, {})) from exc
        check_cancelled()
        check_headers(headers, identity)
        master = decode_json(raw)
        pinned = master.get('identity') if isinstance(master, dict) else None
        if (not isinstance(pinned, dict) or master.get('schema') != 'haneoka-team-builder-data-v1'
                or any(pinned.get(key) != identity[key] for key in ('server', 'releaseId', 'sourceId'))):
            raise ChartDataError('unverified activity scoring data')
        challenges = master.get('challengeMusicTable')
        if (not isinstance(challenges, dict) or challenges.get('identity') != pinned
                or not isinstance(challenges.get('rows'), list)):
            raise ChartDataError('unverified activity association data')
        if trial:
            tracks = _trial_tracks(master, period, event)
            try:
                return self._score(period, event, exchange, identity, tuple(tracks), master, trial_tracks=tracks)
            except (ChartDataError, OSError, ValueError, EOFError) as exc:
                check_cancelled()
                preview = InfographicData(event, exchange, (), master, identity, {}, trial_tracks=tracks)
                raise TrialScoreUnavailable(preview) from exc
        try:
            chart_song_ids = {str(row['liveMusicId']) for row in challenges['rows']
                              if str(row['eventId']) == period.event_id}
        except (KeyError, TypeError) as exc:
            raise ChartDataError('invalid challenge associations') from exc
        if set(song_ids) != chart_song_ids:
            raise ChartDataError('challenge association mismatch')
        try:
            return self._score(period, event, exchange, identity, song_ids, master)
        except (ChartDataError, OSError, ValueError, EOFError) as exc:
            check_cancelled()
            raise ScoreUnavailable(InfographicData(event, exchange, (), master, identity, {})) from exc

    def guide(self, data: InfographicData, *, trial_snapshot: tuple[bytes, str] | None = None) -> ActivityGuide:
        """Project one capture, or a verified scoreless trial preview, for the guide."""
        check_cancelled()
        event, master = data.event, data.master
        identity = release_identity(data.identity, 'jp')

        def fetch(path):
            return self._resource(path, identity)

        try:
            period = window('event', event)
            kind, rankings = event['eventType'], activity_ranking_modes(event)
            if (not master or not data.exchange or kind not in (CHALLENGE_EVENT, TRIAL_EVENT)
                    or any(master['identity'][key] != identity[key] for key in ('server', 'releaseId', 'sourceId'))):
                raise ChartDataError('guide requires complete JP capture')
            source = master['events'][period.id]
            if any(event[k] != source[k] for k in ('id', 'eventType', 'startAt', 'endAt', 'musicId', 'eventItem')):
                raise ChartDataError('guide activity mismatch')
            _verify_trial_effects(source, event)
            tracks = guide_tracks(master, event)
            points = milestones(event, source['tables'])
            shop = limited_shop(data.exchange, event)
            trial, cp = None, ()
            if kind == TRIAL_EVENT:
                if rankings != () or not data.trial_tracks or not trial_snapshot:
                    raise ChartDataError('unverified trial guide')
                trial = trial_guide(data, trial_snapshot, shop, points, fetch)
            else:
                cp = rates(event['boosts']['challenge'])
            exchange = None
            if any(row.reward.resource_type == ITEM and row.reward.id == SR_MEMBER_TICKET for row in points.targets):
                exchange = _member_exchange(fetch('exchange/7'))
            return ActivityGuide(identity, period, source_name(event['title']), event['image'], kind, rankings,
                                 points, exchange, shop, tracks, rates(event['boosts']['live']), cp,
                                 max_bonuses(event['effects']), trial, data.simulation if data.scores else None,
                                 formations(data.scores, tracks))
        except (KeyError, ValueError, AttributeError, IndexError, TypeError) as exc:
            raise ChartDataError('invalid activity guide data') from exc

    def _score(self, period, event, exchange, identity, song_ids, master, *, trial_tracks=None):
        marks = self._resource('ui-marks', identity)
        charts = [self._chart(master, value, identity) for value in song_ids]
        roster = master.get('masterCharacterRoster')
        if (not isinstance(roster, dict) or roster.get('identity') != master['identity']
                or not isinstance(roster.get('rows'), list)
                or not all(isinstance(master.get(key), dict) for key in ('members', 'snapshots', 'bandItems'))):
            raise ChartDataError('activity account data pending')
        characters = [row for row in roster['rows'] if isinstance(row, dict) and row.get('isNonPlayable') is False]
        instruments = list(master['bandItems'].values())
        if (len(characters) != 25 or any(type(row.get('id')) is not int for row in characters)
                or len({row['id'] for row in characters}) != 25 or not instruments):
            raise ChartDataError('activity account baseline no longer matches the roster')
        rank, instrument_level = 30, 15
        for key, item in master['bandItems'].items():
            if (not isinstance(item, dict) or str(item.get('bandItemId')) != key
                    or not isinstance(item.get('levels'), list)
                    or not any(isinstance(r, dict) and r.get('level') == instrument_level for r in item['levels'])):
                raise ChartDataError('activity instrument data pending')
        player = {'characterRanks': {str(row['id']): rank for row in characters}, 'characterTotalRank': rank * len(characters),
                  'bandItems': {str(row['bandItemId']): instrument_level for row in instruments}, 'vipRank': 16,
                  'musicMemory': {}, 'characterMemory': {}}

        def cards(key, prefix):
            result = []
            for card_id, card in master[key].items():
                if not isinstance(card, dict) or type(card.get('id')) is not int or str(card['id']) != card_id:
                    raise ChartDataError('mismatched activity card ID')
                metadata = card.get('catalogMetadata')
                released = source_date(metadata.get('releasedAt')) if isinstance(metadata, dict) else None
                if type(released) is not int:
                    raise ChartDataError('card release time pending')
                if released <= period.start:
                    ident = int(exact_id(card['id']))
                    result.append({'key': prefix + str(ident), 'cardId': ident})
            return result

        payload = {'master': master, 'charts': charts, 'eventId': int(period.event_id), 'player': player,
                   'members': cards('members', 'm'), 'snaps': cards('snapshots', 's')}
        if len(payload['members']) < 5 or len(payload['snaps']) < 5:
            raise ChartDataError('activity cards pending')
        check_cancelled()
        scores = self.solve(payload, self.directory, self.fetch)
        check_cancelled()
        if not isinstance(scores, list) or len(scores) != len(song_ids):
            raise ChartDataError('mismatched activity score results')
        member_ids = {row['key'] for row in payload['members']}
        snap_ids = {row['key'] for row in payload['snaps']}

        def valid_team(keys, allowed):
            return (isinstance(keys, list) and len(keys) == 5 and all(isinstance(k, str) for k in keys)
                    and len(set(keys)) == 5 and set(keys) <= allowed)

        for song_id, row in zip(song_ids, scores):
            if (not isinstance(row, dict) or type(row.get('songId')) is not int or row['songId'] != int(song_id)
                    or type(row.get('proven')) is not bool or type(row.get('score')) is not int
                    or not 0 < row['score'] <= 2**31-1
                    or not valid_team(row.get('members'), member_ids)
                    or not valid_team(row.get('snaps'), snap_ids)
                    or not valid_team(row.get('order'), set(row['members']))):
                raise ChartDataError('invalid activity score result')
            if trial_tracks is not None:
                members = [master['members'][key[1:]] for key in row['members']]
                snaps = [master['snapshots'][key[1:]] for key in row['snaps']]
                people = master.get('characters')
                if (any(type(card.get('rarity')) is not int for card in members + snaps)
                        or not isinstance(people, dict)
                        or any(not isinstance(people.get(str(card.get('characterId'))), dict) for card in members)):
                    raise ChartDataError('trial team details pending')
        inventory = len(member_ids), len(snap_ids)
        simulation = Simulation(*inventory, len(characters), rank, instrument_level, player['vipRank'],
                                len(player['musicMemory']), len(player['characterMemory']))
        return InfographicData(event, exchange, tuple(scores), master, identity, marks,
                               inventory, trial_tracks, simulation)
