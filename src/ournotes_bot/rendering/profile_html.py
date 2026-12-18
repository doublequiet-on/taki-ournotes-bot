# L3: captured character and stage views -> data for the reviewed HTML templates.
"""The query layer selects the people and rounds. Templates never read the clock."""
import re
from html import escape
from itertools import groupby

from ..domain.regions import REGIONS
from .html_sheet import HtmlSheet

_BANDS = {1: '#3388BB', 2: '#881144', 3: '#FF7788', 4: '#AA22EE', 5: '#FFAA33'}
_PROFILE = ('nickname', 'constellation', 'height', 'school', 'schoolClass', 'hobby',
            'favoriteFood', 'hatedFood', 'catchCopy', 'description')


def _person(person, locale):
    def field(key):
        values = person.fields.get(key, {})
        return values.get(locale) or values.get('zh') or values.get('ja') or values.get('en') or ''

    full_name = person.names.get(locale) or person.name
    stage, _, name = full_name.rpartition(' / ')
    color = person.color.lstrip('#')
    month, day = person.birthday or (None, None)
    return {
        'id': person.id, 'band': person.band_id, 'name': escape(name), 'stage': escape(stage),
        'color': '#' + color if re.fullmatch('[A-Fa-f0-9]{6}', color) else _BANDS[person.band_id],
        'part': escape(field('bandPart')), 'english': escape(field('englishName').split(' / ')[-1]),
        'voiceActor': escape(re.sub(r'^CV[.．]?\s*', '', field('voiceActor'))),
        'birth': {'month': month, 'day': day},
        **{key: escape(field(key)) for key in _PROFILE},
    }


def build_character(view, locale='zh'):
    records = view.characters
    if not records or any(p.id not in range(1, 26) or p.band_id not in _BANDS or p.non_playable for p in records):
        # This set of portraits is calibrated for the five original bands.
        return None
    if view.layout == 'character':
        kind = 'profile'
    elif view.layout == 'directory':
        kind = 'band' if len({p.band_id for p in records}) == 1 else 'directory'
    else:
        kind = 'candidates' if view.title.startswith('角色候选') else 'part'
    bands = {p.band_id: {'name': escape(p.band_names.get(locale) or p.band), 'color': _BANDS[p.band_id]}
             for p in records}
    groups = []
    for _, members in groupby(records, key=lambda p: p.band_id):
        ids = [p.id for p in members]
        groups.extend(ids[i:i + 5] for i in range(0, len(ids), 5))
    hints = (view.visual_footer or ()) + tuple(t for t in view.footer if '旧缓存' in t or '尚未保存' in t)
    model = dict(view=kind, people=[_person(p, locale) for p in records],
                 groups=groups, bands=bands, hints=hints)
    return HtmlSheet('character', model, {}, 1440)


def _round(entry):
    if entry is None:
        return None
    return dict(startAt=entry.start, endAt=entry.end, musicType=entry.attribute, missions=entry.missions)


def build_stage(arena):
    region = REGIONS[arena.region]
    if not any(b.current or b.upcoming for b in arena.bands) or arena.status == '已结束':
        return None
    bands = [dict(id=b.band, name=escape(b.name), current=_round(b.current),
                  next=[_round(item) for item in b.upcoming], hasRules=b.has_rules) for b in arena.bands]
    return HtmlSheet('stage', {
        'region': region.code, 'label': region.label, 'zone': region.zone_label,
        'offset': region.tz.utcoffset(None).total_seconds() / 3600,
        'solo': arena.solo, 'status': arena.status, 'bands': bands,
        'season': dict(season=arena.season, startAt=arena.start, endAt=arena.end),
    }, {}, 1080, 2)
