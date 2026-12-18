# L3
# Input: Character name, verified alias, ID or explicit filters and one captured catalog.
# Output: Band-grouped directory or profile using published game fields.
# Pos: Query / Deterministic character information.
# Effects: Reads the established local alias registry; no model or source calls.
import re
import unicodedata

from ..data import CHARACTER_ALIASES, character_identity, normalize
from ..domain.info_catalog import character_options
from .contracts.info import InfoAnswer, InfoRow, InfoView
from .entity_lexicon import band_name_variants, character_name_variants, information_alias_entries
from .info_filters import separate_words
from .info_query import answer, available, footer, text_value, unavailable

HELP = '/查角色 [姓名、昵称、ID、乐队或担当]  例如 /查角色 MyGO 吉他 或 /查角色 灯 #2。'
SINGLE_LATIN_LETTER = re.compile(r'[a-z]')
FILTER_FIELD = re.compile(r'(乐队|担当|角色)=(.*)')
CHARACTER_ID = re.compile(r'(?:#|id=?)?([0-9]{1,16})', re.I)
PARTS = {
    normalize(term): label
    for label, terms in {
        '主唱': ('vo', 'vocal', '主唱', 'ボーカル'),
        '吉他': ('gt', 'guitar', '吉他', 'ギター'),
        '贝斯': ('ba', 'bass', '贝斯', '貝斯', 'ベース'),
        '鼓': ('dr', 'drum', 'drums', '鼓', '鼓手', '架子鼓', 'ドラム'),
        '键盘': ('key', 'keyboard', '键盘', '鍵盤', 'キーボード'),
        'DJ': ('dj',),
        '操控': ('mp', 'manipulator', '操控', 'マニピュレーター'),
    }.items()
    for term in terms
}
FIELD_LABELS = {
    'nickname': '昵称', 'englishName': '英文名', 'bandPart': '乐队担当',
    'voiceActor': '配音', 'catchCopy': '角色介绍', 'description': '简介',
    'height': '身高', 'constellation': '星座', 'school': '学校',
    'schoolClass': '班级', 'favoriteFood': '喜欢的食物', 'hatedFood': '不喜欢的食物', 'hobby': '兴趣',
}


def _display_name(person):
    return person.name.rsplit(' / ', 1)[-1] if person.band_id == 2 else person.name


def _names(person):
    values = (person.name, *person.names.values(), *person.fields.get('nickname', {}).values(),
              *person.fields.get('englishName', {}).values())
    return {normalize(part) for value in values if value for part in (value, *value.split('/')) if part.strip()}


class Roster:
    """Exact names in this snapshot take precedence over search-only aliases."""

    def __init__(self, people):
        self.names = {}
        self.bands = {}
        self.aliases = {}
        identities = {}
        for person in people:
            for name in _names(person):
                self.names.setdefault(name, set()).add(person.id)
            for name in (person.name, *person.names.values()):
                if name:
                    identities.setdefault(character_identity(name), set()).add(person.id)
                    for variant in character_name_variants(name):
                        self.aliases.setdefault(variant, set()).add(person.id)
            for name in (person.band, *person.band_names.values()):
                if name:
                    for variant in band_name_variants(name):
                        self.bands.setdefault(variant, set()).add(person.id)
        for alias, target in CHARACTER_ALIASES.items():
            if target.display in identities:
                self.aliases.setdefault(alias, set()).update(identities[target.display])
        band_aliases = {}
        for kind, alias, target in information_alias_entries():
            if kind == 'character':
                ids = self.names.get(normalize(target)) or identities.get(character_identity(target))
                if ids:
                    self.aliases.setdefault(normalize(alias), set()).update(ids)
            elif kind == 'band' and (ids := self.bands.get(normalize(target))):
                band_aliases.setdefault(normalize(alias), set()).update(ids)
        self.bands = band_aliases | self.bands
        self.terms = self.names.keys() | self.bands.keys() | self.aliases.keys()
        self.longest = max(map(len, self.terms), default=0)

    def prefix(self, words, field=None):
        # Do not split an English name (Ave Mujica, Tomori Takamatsu, …).
        best = None
        for stop in range(1, len(words) + 1):
            key = normalize(' '.join(words[:stop]))
            if not key or len(key) > self.longest:
                break
            people = self.names.get(key) or self.aliases.get(key)
            if people and field != '乐队':
                best = stop, '角色', people
            elif key in self.bands and field != '角色':
                best = stop, '乐队', self.bands[key]
        return best

    def partial(self, term, field):
        needle = normalize(term)
        if not needle or SINGLE_LATIN_LETTER.fullmatch(needle):
            return None
        for kind, names in (('角色', self.names), ('角色', self.aliases), ('乐队', self.bands)):
            if field and field != kind:
                continue
            ids = {ident for name, values in names.items() if needle in name for ident in values}
            if ids:
                return 1, kind, ids
        return None


def _directory(people, catalog, *, candidate=False, notes=()):
    people = tuple(sorted(people, key=lambda p: (p.band_id if p.band_id is not None else 999, p.order, p.id)))
    bands = {p.band for p in people}
    title = '角色候选' if candidate else '角色目录'
    if len(bands) == 1:
        title += ' · ' + next(iter(bands))
    rows = (InfoRow(_display_name(p), (f'角色 ID {p.id}',), p.face_url or p.image_url,
                    f'/查角色 {p.id}', label=' · '.join(v for v in (p.band if candidate else '',text_value(p.fields.get('bandPart', {}))) if v),
                    group=p.band,
                    image_kind='square' if p.face_url else 'portrait') for p in people)
    return answer((InfoView(title, f'按乐队排列 · 共 {len(people)} 位', rows=tuple(rows), footer=(*footer(catalog, shared=True), *notes),
                            layout='directory',
                            presentation='character', characters=people, visual_footer=notes),))


def _detail(person, catalog, notes):
    display = _display_name(person)
    rows = [InfoRow('基本资料', (f'角色 ID {person.id}', f'乐队：{person.band}'),kind='fact')]
    prose=[]
    if display != person.name:
        rows.append(InfoRow('艺名', (person.name.rsplit(' / ', 1)[0],),kind='fact'))
    if person.birthday:
        month, day = person.birthday
        rows.append(InfoRow('生日', (f'{month}月{day}日',),kind='fact'))
    for key, label in FIELD_LABELS.items():
        value = text_value(person.fields.get(key, {}))
        if value:
            (prose if key in ('catchCopy','description') else rows).append(InfoRow(label, (value,),
                kind='prose' if key in ('catchCopy','description') else 'fact'))
    rows.extend(prose)
    rows.extend((InfoRow('成员卡', command=f'/查卡 角色={display}', kind='links'),
                 InfoRow('留影卡', command=f'/查留影卡 角色={display}', kind='links')))
    return answer((InfoView(display, person.band, person.image_url or person.face_url,
                            tuple(rows), (*footer(catalog, shared=True), *notes), 'character',
                            presentation='character', characters=(person,), visual_footer=notes),))


def _no_results(catalog, message, *, notes=()):
    return answer((InfoView('角色目录', message, footer=(*footer(catalog, shared=True), *notes, HELP)),), 'no_results')


def _part(term):
    return PARTS.get(normalize(term).rstrip('.'))


def _select(query, people, catalog):
    query = re.sub(r'\s*=\s*', '=', query)
    query = re.sub(r'(?<!\S)(id|#)\s+(?=\d)', r'\1', query, flags=re.I)
    words = re.sub(r'[,、/]', ' ', query).split()
    if not words:
        return InfoAnswer(HELP, 'invalid_arguments')
    roster = Roster(people)
    words = separate_words(words, roster.terms | PARTS.keys())
    valid_ids = {str(p.id): p.id for p in people}
    names, bands, parts = set(), set(), set()
    missing = []
    while words:
        field = None
        if marker := FILTER_FIELD.fullmatch(words[0]):
            field, words[0] = marker.groups()
            if not words[0] or '=' in words[0]:
                return InfoAnswer(HELP, 'invalid_arguments')
        first = words[0]
        if field in (None, '角色') and (match := CHARACTER_ID.fullmatch(first)):
            number = match[1]
            if number in valid_ids:
                names.add(valid_ids[number])
            else:
                missing.append(number)
            words = words[1:]
            continue
        if not normalize(first) or normalize(first).isdecimal() or '=' in first:
            return InfoAnswer(HELP, 'invalid_arguments')
        if field in (None, '担当') and (part := _part(first)):
            parts.add(part)
            words = words[1:]
            continue
        if field == '担当':
            return InfoAnswer('担当可用主唱、吉他、贝斯、鼓、键盘、DJ 或操控。' + HELP, 'invalid_arguments')
        match = roster.prefix(words, field) or roster.partial(first, field)
        if not match:
            return _no_results(catalog, '没有找到符合条件的角色。')
        stop, kind, ids = match
        (names if kind == '角色' else bands).update(ids)
        words = words[stop:]

    notes = ('未找到角色 ID ' + '、'.join(dict.fromkeys(missing)),) if missing else ()
    matches, unknown = [], False
    for person in people:
        if (bands and person.id not in bands) or ((names or missing) and person.id not in names):
            continue
        if parts:
            roles = {_part(part) for value in person.fields.get('bandPart', {}).values() if value
                     for part in unicodedata.normalize('NFKC', value).split('&')}
            unknown |= not roles or None in roles
            if not parts.intersection(roles):
                continue
        matches.append(person)
    if unknown:
        notes += ('部分角色的乐队担当未确认，结果仅含已确认的角色。',)
    if not matches:
        return _no_results(catalog, '没有找到符合条件的角色。', notes=notes)
    if len(matches) == 1:
        return _detail(matches[0], catalog, notes)
    return _directory(matches, catalog, candidate=bool(names), notes=notes)


def execute_character(query, repository):
    query = unicodedata.normalize('NFKC', query).strip()
    if query and not normalize(query):
        return InfoAnswer(HELP, 'invalid_arguments')
    catalog = repository.capture_catalog()
    if not available(catalog, 'characters'):
        return unavailable('角色')
    people = character_options(catalog.characters)
    if not people:
        return _no_results(catalog, '当前资料没有角色记录。')
    return _select(query, people, catalog) if query else _directory(people, catalog)
