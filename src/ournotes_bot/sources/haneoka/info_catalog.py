# L3
# Input: Validated pinned JP/intl documents already collected by CatalogRepository.
# Output: Character, gacha and event records with explicit source/relationship coverage.
# Pos: Sources / Haneoka information catalog; see ../L2-2.md.
# Effects/Dependencies: Pure conversion; no I/O, card-derived roster or foreign-source fill.

from __future__ import annotations

from dataclasses import replace
from datetime import date
import logging
import re

from ...domain.info_catalog import (ACTIVITY_ATTRIBUTES, CHALLENGE_EVENT, TRIAL_EVENT, ActivityCalendar, ActivityFact, ActivityInfo, CardRef,
                                    CharacterInfo, GachaInfo, InfoCatalog, TrialSong, activity_ranking_modes)
from .catalog_assets import asset_url, attribute_url, event_banner_path
from .catalog_text import LANGUAGES, localized, original, translated
from .activity_details import project_details
from .gacha_details import with_gacha_details
from .schedule_notices import notice_period

logger = logging.getLogger(__name__)


def _integer(value, minimum=0, maximum=2**53 - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("invalid information catalog integer")
    return value


def _plain(value):
    value = re.sub(r"<br\s*/?>", "\n", value, flags=re.I)
    value = re.sub(r"</?(?:color|size|b|i)(?:=[^>]*)?>", "", value, flags=re.I)
    return value.replace("\r\n", "\n").strip()


def _text(row, peer, key, matched):
    value = row.get(key, [])
    if key == "bandPart" and isinstance(value, str):
        return {locale: _plain(value) for locale in LANGUAGES}
    return {locale: _plain(text) for locale, text in
            localized(translated(value, peer.get(key), matched=matched)).items()}


def _image(path, release):
    if not path:
        return ""
    # Optional source artwork may lack an approved asset route. Facts remain useful;
    # only allowlisted images are sent to the renderer/download boundary.
    try:
        return asset_url(path, release)
    except ValueError:
        return ""


def _time(value):
    if value is None or value == []:
        return None
    if not isinstance(value, list) or len(value) > 10:
        raise ValueError("invalid information catalog time")
    if value[0] is None:
        return None
    milliseconds = _integer(value[0], 0, 253402300799999)
    return milliseconds / 1000 if milliseconds else None


def _rows(document, key):
    rows = document.get(key)
    if rows is None:
        return {}, False
    if not isinstance(rows, dict) or len(rows) > 5000:
        raise ValueError("invalid information catalog collection")
    return rows, True


def _identity(key, row, field):
    if not isinstance(row, dict) or not isinstance(key, str) or not re.fullmatch(r"[1-9][0-9]*", key):
        raise ValueError("invalid information catalog row")
    ident = int(key)
    if str(row.get(field)) != key:
        raise ValueError("information catalog identity mismatch")
    return _integer(ident, 1)


def _sequence(row, name):
    value = row.get(name)
    if value is None:
        return (), False
    if not isinstance(value, list) or len(value) > 20000 or any(not isinstance(v, dict) for v in value):
        raise ValueError("invalid information catalog relation")
    return value, True


def _card_refs(rows):
    refs = set()
    for row in rows:
        resource_type = row.get("resourceType")
        if resource_type in (2, 3) and type(resource_type) is int:
            refs.add(CardRef(resource_type, _integer(row.get("resourceId"), 1)))
    return tuple(sorted(refs))


def _levels(song):
    names = ('EASY', 'NORMAL', 'HARD', 'EXPERT')
    levels = {}
    for row in song.get('difficulty') or ():
        if not isinstance(row, dict):
            continue
        index = row.get('difficulty')
        value = row.get('playLevel')
        if (type(index) is int and 0 <= index < len(names)
                and row.get('difficultyName', names[index]) == names[index].lower()
                and type(value) is int and 0 < value < 100):
            levels[index] = value if index not in levels else None
    return tuple((names[i], value) for i, value in sorted(levels.items()) if value is not None)


def _event_songs(document, event, start, release):
    if event.get('eventType') not in (CHALLENGE_EVENT, TRIAL_EVENT) or start is None:
        return ()

    def color(value):
        return value if type(value) is int and value in ACTIVITY_ATTRIBUTES else None

    result = []
    start_ms = round(start * 1000)
    songs, _ = _rows(document, 'songs')
    for key, song in songs.items():
        try:
            links, _ = _sequence(song, 'challengeEvents')
        except ValueError:
            logger.warning('歌曲 %s 活动关联资料无效，跳过活动曲关联', key)
            continue
        matches = [link for link in links if link.get('id') == str(event['id'])
                   and link.get('startAt') == start_ms]
        if not matches:
            continue
        ident = _identity(key, song, 'musicId')
        attributes = {color(link.get('musicType')) for link in matches}
        title = _text(song, {}, 'musicTitle', False)['zh'] or f'歌曲 ID {ident}'
        result.append(TrialSong(ident, title, _image(song.get('jacketUrl'), release),
                                attributes.pop() if len(attributes) == 1 else None,
                                color(song.get('musicType')), _time(song.get('publishedAt')), _levels(song)))
    return tuple(sorted(result, key=lambda song: (song.id != event.get('musicId'), song.id)))


def character_flags(roster, identity):
    pinned = roster.get("identity") if isinstance(roster, dict) else None
    if (not isinstance(pinned, dict) or pinned.get("server") not in {"jp", "intl"}
            or any(pinned.get(k) != identity.get(k) for k in ("server", "releaseId", "sourceId"))
            or roster.get("status") != "complete" or roster.get("sourceTable") != "MasterCharacter"):
        raise ValueError("unverified character roster")
    rows, present = _sequence(roster, "rows")
    if not present or not rows:
        raise ValueError("empty character roster")
    flags = {}
    for row in rows:
        ident = _integer(row.get("id"), 1)
        flag = row.get("isNonPlayable")
        if ident in flags or type(flag) is not bool:
            logger.warning("角色 %s 可用标志缺失或冲突", ident)
            flag = None
        flags[ident] = flag
    return {cid: flag for cid, flag in flags.items() if flag is not None}


def _event_details(server, document, identity, row, start, end, *, jp_notices=None):
    release = identity['releaseId']
    event_type = _integer(row['eventType']) if row.get('eventType') is not None else None
    notice = notice_period(server, event_type, int(row['id']), _text(row, {}, 'title', False)['ja'], start, end)
    tracks = _event_songs(document, row, start, release)
    recruitments, ready = _sequence(row, 'recruitments')
    complete = ready
    confirmed = []
    featured = set()
    for link in recruitments:
        pool = document.get('gacha', {}).get(str(link.get('id')))
        if pool and any(field in link and link[field] != pool.get(field)
                        for field in ('startAt', 'endAt', 'title')):
            complete = False
            continue
        confirmed.append(link)
        if pool and link.get('relation') == 'event-bonus-pickup' and str(pool.get('id')) == str(link.get('id')):
            evidence = link.get('evidence')
            shown = pool.get('featured')
            if (isinstance(evidence, list) and isinstance(shown, list) and 0 < len(evidence) <= 20000
                    and all(isinstance(item, dict) and type(item.get('resourceId')) is int
                            and 0 < item['resourceId'] <= 2**53 - 1 for item in evidence)
                    and _card_refs(evidence) == _card_refs(shown)):
                featured.update(_card_refs(shown))
    if ready:
        row = {**row, 'recruitments': confirmed}
    sections = project_details(row, lambda path: _image(path, release),
                               lambda value: attribute_url(document.get('ui-marks', {}), value, release, server))
    featured.intersection_update(CardRef(*f.reference) for section in sections if section.name == '加成'
                                 for f in section.facts if f.reference)
    recruitment = next(group for group in sections if group.name == '卡池')
    linked = []
    for fact in recruitment.facts:
        if fact.group != '关联卡池':
            continue
        pool = document.get('gacha', {}).get(fact.gacha_id)
        if pool and str(pool.get('id')) == fact.gacha_id:
            category = pool.get('category', '')
            first, last = _time(pool.get('startAt')), _time(pool.get('endAt'))
            if server == 'jp':
                corrected = jp_notices.get(fact.gacha_id)
            else:
                corrected = notice_period(server, category, int(fact.gacha_id), _text(pool, {}, 'title', False)['ja'],
                                          first, last)
            fact = replace(fact, gacha_category=category, gacha_start_at=corrected.start_at if corrected else first,
                           gacha_end_at=corrected.end_at if corrected else last)
        linked.append(fact)
    sections = tuple(replace(s, facts=tuple(linked), complete=complete) if s is recruitment else s for s in sections)
    pt = _card_refs([entry for entry in row.get('rewards') or ()
                     if entry.get('sourceTable') == 'MasterEventAchievementReward'
                     and type(entry.get('raw', {}).get('_eventPoint')) is int and entry['raw']['_eventPoint'] >= 0
                     and not entry.get('unresolvedRewardId') and entry.get('resourceType') == 2])
    shops = document.get('event-shops', {})
    badge = row.get('eventItem') or {}
    matches = []
    if (start and isinstance(badge, dict) and badge.get('resourceType') == 1
            and isinstance(shops, dict) and shops.get('identity') == identity):
        matches = [shop for shop in shops.get('entries', ())
                   if shop['start'] == round(start * 1000) and shop['currency'] == badge.get('resourceId')]
    exchange = ()
    if len(matches) == 1:
        exchange = tuple(CardRef(3, _integer(key, 1)) for key in matches[0]['cards']
                         if str(key) in document.get('support-cards', {}))
    if server == 'intl' and exchange:
        extras = []
        for ref in exchange:
            card = document['support-cards'][str(ref.id)]
            _identity(str(ref.id), card, 'supportCardId')
            name = _text(card, {}, 'prefix', False)['zh'] or f'留影卡 #{ref.id}'
            art = _image(card.get('images', {}).get('thumbnail'), release)
            extras.append(ActivityFact(name, image_url=art, image_kind='wide', preview=True, group='奖励卡牌',
                                       reference=(3, ref.id), reward_label='兑换',
                                       card_attribute=card.get('cardType'), card_rarity=card.get('rarity')))
        sections = tuple(replace(s, facts=(*s.facts, *extras)) if s.name == '奖励' else s for s in sections)
    return dict(details=sections, notice=notice, event_type_id=event_type, ranking_modes=activity_ranking_modes(row),
                trial_songs=tracks if event_type == TRIAL_EVENT else (),
                challenge_songs=tracks if event_type == CHALLENGE_EVENT else (),
                pt_cards=pt, exchange_cards=exchange, featured_cards=tuple(sorted(featured)))


def convert_characters(documents, identity, fetched_at, people):
    """Resolve the supplied profiles against their own release's roster and bands."""
    document, other = documents[identity.get("server", "jp")], documents["intl"]
    release = identity["releaseId"]
    common = dict(release=release, source_id=identity["sourceId"], fetched_at=fetched_at)
    characters = []
    flags = {}
    if document.get("masterCharacterRoster") is not None:
        try:
            flags = character_flags(document["masterCharacterRoster"], identity)
        except ValueError:
            logger.warning("角色可用标志未通过同版校验，保留原人物资料")
    bands, _ = _rows(document, "bands")
    other_people, _ = _rows(other, "characters")
    other_bands, _ = _rows(other, "bands")
    text_fields = ("nickname", "englishName", "bandPart", "voiceActor", "description", "catchCopy",
                   "height", "constellation", "school", "schoolClass", "favoriteFood", "hatedFood", "hobby")
    for key, row in people.items():
        ident = _identity(key, row, "characterId")
        peer = other_people.get(key, {})
        matched = (peer.get("characterId") == ident and row.get("bandId") == peer.get("bandId")
                   and original(row.get("characterName")) == original(peer.get("characterName")))
        names = _text(row, peer, "characterName", matched)
        band_id = row.get("bandId")
        if band_id is not None:
            band_id = _integer(band_id) or None
        band = bands.get(str(band_id), {})
        band_peer = other_bands.get(str(band_id), {})
        band_names = _text(band, band_peer, "bandName", bool(band) and band.get("bandId") == band_peer.get("bandId"))
        birthday = row.get("birthday")
        born = None
        if birthday:
            if not isinstance(birthday, dict):
                raise ValueError("invalid character birthday")
            month, day = birthday.get("month"), birthday.get("day")
            if month and day:
                date(2000, _integer(month, 1, 12), _integer(day, 1, 31))
                born = (month, day)
        color = row.get("colorCode", "")
        if not isinstance(color, str) or not re.fullmatch(r"#?[a-fA-F0-9]{6}", color):
            color = ""
        characters.append(CharacterInfo(
            ident, names["zh"] or f"角色 {ident}", names, band_id, band_names["zh"], band_names,
            _integer(row.get("displayOrder", 0)),
            _image(row.get("profileImage") or row.get("thumbnailImage"), release),
            _image(row.get("faceImage"), release), color,
            {field: _text(row, peer, field, matched) for field in text_fields}, born,
            non_playable=flags.get(ident), **common))
    return characters


def convert_info(documents, identity, fetched_at, identity_intl=None):
    server = identity.get("server", "jp")
    if server not in {"jp", "intl"}:
        raise ValueError("unsupported catalog region")
    document, other = documents[server], documents["intl"]
    release = identity["releaseId"]
    common = dict(release=release, source_id=identity["sourceId"], fetched_at=fetched_at)
    people, ready = _rows(document, "characters")
    characters = convert_characters(documents, identity, fetched_at, people)
    gachas, activities = [], []
    available = {"characters"} if ready else set()

    for resource, label in (("gacha", "gachas"), ("events", "activities")):
        if resource == "events":
            gachas = with_gacha_details(gachas, document, identity, _time, lambda path: _image(path, release))
            jp_notices = {str(pool.id): pool.notice for pool in gachas if pool.notice}
        rows, ready = _rows(document, resource)
        if ready:
            available.add(label)
        peers, _ = _rows(other, resource)
        for key, row in rows.items():
            ident = _identity(key, row, "id")
            if resource == "events" and row.get("kind") != "game-event":
                continue
            peer = peers.get(key, {})
            matched = (str(peer.get("id")) == key and row.get("kind") == peer.get("kind")
                       and original(row.get("title")) == original(peer.get("title")))
            names = _text(row, peer, "title", matched)
            start_at, end_at = _time(row.get("startAt")), _time(row.get("endAt"))
            if start_at is not None and end_at is not None and start_at >= end_at:
                raise ValueError("invalid information catalog time interval")
            image = event_banner_path(document, identity, key) if resource == 'events' else row.get('image')
            base = dict(id=ident, title=names["zh"] or f"{ident}", names=names,
                        image_url=_image(image, release), start_at=start_at,
                        end_at=end_at, description=_text(row, peer, "description", matched), **common)
            relations = set()
            if resource == "gacha":
                featured, known = _sequence(row, "featured")
                if known:
                    relations.add("featured_cards")
                    if all(type(r.get("pickup")) is bool for r in featured):
                        relations.add("pickup_cards")
                condition = row.get("displayCondition")
                if condition is not None:
                    condition = _integer(condition)
                category = row.get("category", "")
                if not isinstance(category, str) or len(category) > 64:
                    raise ValueError("invalid gacha category")
                limited = row.get("limited")
                if limited is not None and type(limited) is not bool:
                    raise ValueError("invalid gacha limited flag")
                notice = notice_period(server, category, ident, names['ja'], start_at, end_at)
                gachas.append(GachaInfo(**base, display_condition=condition, category=category, limited=limited,
                    notice=notice,
                    pickup_cards=_card_refs([r for r in featured if r.get("pickup") is True]),
                    featured_cards=_card_refs(featured), available_relations=frozenset(relations)))
            else:
                effects, known = _sequence(row, "effects")
                if known:
                    relations.add("bonus_cards")
                targets = []
                for effect in effects:
                    linked = effect.get("targets", {})
                    if not isinstance(linked, dict):
                        raise ValueError("invalid event effect targets")
                    for kind in ("memberCard", "supportCard"):
                        if kind in linked:
                            if not isinstance(linked[kind], dict):
                                raise ValueError("invalid event card target")
                            targets.append(linked[kind])
                rewards, known = _sequence(row, "rewards")
                if known and not any(r.get("unresolvedRewardId") for r in rewards):
                    relations.add("reward_cards")
                pickups, known = _sequence(row, "pickupCards")
                if known:
                    relations.add("pickup_cards")
                music_id = row.get("musicId")
                if music_id is not None:
                    music_id = _integer(music_id)
                activities.append(ActivityInfo(**base, display_end_at=_time(row.get("displayEndAt")),
                    **_event_details(server, document, identity, row, start_at, end_at, jp_notices=jp_notices),
                    detail_image_url=_image(row.get('backgroundImage'),release),logo_url=_image(row.get('logo'),release),
                    bonus_cards=_card_refs(targets), reward_cards=_card_refs(rewards),
                    pickup_cards=_card_refs(pickups), song_ids=(music_id,) if music_id else (),
                    available_relations=frozenset(relations)))
    calendars = {}
    if 'activities' in available:
        calendars[server] = ActivityCalendar(tuple(activities), release, identity['sourceId'], fetched_at)
    if server == 'jp' and identity_intl is not None and 'events' in other:
        # Convert the intl calendar from its own timestamps and pinned identity.
        # JP data is never used to fill a missing international event date.
        rows, _ = _rows(other, 'events')
        intl_records = []
        for key, row in rows.items():
            ident = _identity(key, row, 'id')
            if row.get('kind') != 'game-event':
                continue
            start, end = _time(row.get('startAt')), _time(row.get('endAt'))
            if start is not None and end is not None and start >= end:
                raise ValueError('invalid international activity interval')
            names = _text(row, {}, 'title', False)
            intl_records.append(ActivityInfo(ident, names['zh'] or str(ident), names,
                **_event_details('intl', other, identity_intl, row, start, end),
                image_url=_image(row.get('image'), identity_intl['releaseId']),
                start_at=start, end_at=end, release=identity_intl['releaseId'],
                source_id=identity_intl['sourceId'], fetched_at=fetched_at))
        calendars['intl'] = ActivityCalendar(tuple(intl_records), identity_intl['releaseId'],
                                               identity_intl['sourceId'], fetched_at)
    return InfoCatalog(tuple(sorted(characters, key=lambda c: (c.band_id or 0, c.order, c.id))),
                       tuple(sorted(gachas, key=lambda g: g.id)), tuple(sorted(activities, key=lambda e: e.id)),
                       frozenset(available), calendars)
