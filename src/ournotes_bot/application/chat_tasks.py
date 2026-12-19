# L3: Short-lived actor-local research plans and public group song references.
# Effects: Bounded memory only; delivery ACK publishes a plan, never source facts.
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field
import json
import time
import re

from ..query.entity_lexicon import EntityRef, find_anchor, named_song_versions
from ..query.song_analysis_intent import Deck, SongAnalysis
from ..structured_query import QuerySpec, resolve_query


CHART_FIELDS = ('notes', 'level', 'play_level')
FIELDS = ('summary', 'skills', 'attributes', 'color', 'missions', *CHART_FIELDS, 'difficulties')
RESOURCES = {'song': 'songs', 'card': 'cards', 'support_card': 'support_cards'}
CATALOG_ENTITY_KINDS = frozenset({'song', 'card', 'support_card', 'gacha', 'event', 'character'})
_MAX_DISCOVERED_ENTITIES = 12
_MAX_READ_ITEMS = 16
_MAX_OPEN_GAPS = 6
_MAX_QUESTION_CHARS = 240
_MAX_GAP_CHARS = 120
_MAX_LABEL_CHARS = 80
_MAX_SESSION_CONTEXT_CHARS = 800
_SUPPORT_CUE = re.compile(r'SNAP|留影|快照|支援卡', re.I)
_MEMBER_CUE = re.compile(r'角色卡|成[员員]卡')


def _compact_text(value, limit: int) -> str:
    text = ' '.join(str(value or '').split())
    return text[:limit] if len(text) > limit else text


@dataclass
class ResearchTask:
    goal: str = ''
    requirements: list = field(default_factory=list)
    entities: dict = field(default_factory=dict)
    targets: list = field(default_factory=list)
    readings: dict = field(default_factory=dict)
    # Chunk IDs actually present in this turn's model transcript. Each binding
    # in a requirement identifies the object the model says the passage supports.
    knowledge_chunks: set = field(default_factory=set)
    source_messages: dict = field(default_factory=dict)
    updated: float = 0
    revision: int = 0
    delivery: str = ''
    transition: str = ''
    analysis: SongAnalysis | None = None
    last_question: str = ''
    discovered_entities: dict[str, dict] = field(default_factory=dict)
    read_items: list[dict] = field(default_factory=list)
    open_gaps: list[str] = field(default_factory=list)
    catalog_version: str = ''

    def has_findings(self) -> bool:
        return bool(self.discovered_entities or self.read_items or self.open_gaps)

    def record_entity(self, kind: str, ident, title: str, *, server: str = 'jp') -> str:
        ref = entity_ref(kind, ident)
        clean_title = _compact_text(title, _MAX_LABEL_CHARS)
        clean_server = _compact_text(server, 16)
        self.discovered_entities.pop(ref, None)
        self.discovered_entities[ref] = dict(kind=kind, id=ident, title=clean_title, server=clean_server)
        while len(self.discovered_entities) > _MAX_DISCOVERED_ENTITIES:
            self.discovered_entities.pop(next(iter(self.discovered_entities)))
        if kind in RESOURCES:
            existing = self.entities.get(ref, {})
            self.entities[ref] = {
                **existing,
                'ref': ref,
                'kind': kind,
                'id': ident,
                'name': clean_title or existing.get('name', ''),
            }
        return ref

    def record_read(self, tool: str, ref: str, label: str = '', *, server: str = '') -> None:
        clean_tool = _compact_text(tool, 40)
        clean_ref = _compact_text(ref, 80)
        clean_label = _compact_text(label, _MAX_LABEL_CHARS)
        clean_server = _compact_text(server, 16)
        if not clean_tool and not clean_ref:
            return
        entry = dict(tool=clean_tool, ref=clean_ref, label=clean_label, server=clean_server)
        self.read_items = [
            item for item in self.read_items
            if item != entry and not (
                clean_label and not item.get('label')
                and item.get('tool') == clean_tool
                and item.get('ref') == clean_ref
                and item.get('server') == clean_server
            )
        ]
        self.read_items.append(entry)
        if len(self.read_items) > _MAX_READ_ITEMS:
            self.read_items = self.read_items[-_MAX_READ_ITEMS:]

    def record_gap(self, gap: str) -> None:
        text = _compact_text(gap, _MAX_GAP_CHARS)
        if not text:
            return
        self.open_gaps = [item for item in self.open_gaps if item != text]
        self.open_gaps.append(text)
        if len(self.open_gaps) > _MAX_OPEN_GAPS:
            self.open_gaps = self.open_gaps[-_MAX_OPEN_GAPS:]

    def clear_gaps(self) -> None:
        self.open_gaps.clear()

    def session_context(self) -> dict:
        if not self.has_findings():
            return {}
        payload = {}
        question = _compact_text(self.last_question, _MAX_QUESTION_CHARS)
        if question:
            payload['last_question'] = question
        if self.discovered_entities:
            payload['discovered_entities'] = {
                ref: dict(item) for ref, item in list(self.discovered_entities.items())[-_MAX_DISCOVERED_ENTITIES:]
            }
        if self.read_items:
            payload['read_items'] = [dict(item) for item in self.read_items[-_MAX_READ_ITEMS:]]
        if self.open_gaps:
            payload['open_gaps'] = [_compact_text(item, _MAX_GAP_CHARS) for item in self.open_gaps[-_MAX_OPEN_GAPS:]]

        def serialized_len() -> int:
            return len(json.dumps(payload, ensure_ascii=False))

        while serialized_len() >= _MAX_SESSION_CONTEXT_CHARS:
            if payload.get('read_items'):
                payload['read_items'].pop(0)
                if not payload['read_items']:
                    payload.pop('read_items', None)
            elif len(payload.get('discovered_entities', ())) > 2:
                entities = payload['discovered_entities']
                entities.pop(next(iter(entities)))
            elif len(payload.get('last_question', '')) > 80:
                payload['last_question'] = payload['last_question'][:80]
            elif len(payload.get('open_gaps', ())) > 2:
                payload['open_gaps'].pop(0)
            elif payload.get('discovered_entities'):
                entities = payload['discovered_entities']
                entities.pop(next(iter(entities)))
                if not entities:
                    payload.pop('discovered_entities', None)
            elif payload.get('open_gaps'):
                payload['open_gaps'].pop(0)
                if not payload['open_gaps']:
                    payload.pop('open_gaps', None)
            elif payload.get('last_question'):
                payload.pop('last_question', None)
            else:
                break
        return payload

    def coverage(self):
        rows = []
        for item in self.requirements:
            missing = [f'{ref}/{name}' for ref in item['entity_refs'] for name in item['fields']
                       if name not in self.readings.get(ref, ()) and
                       (not item.get('difficulty') or f"{name}:{item['difficulty']}" not in self.readings.get(ref, ()))]
            if item['fields'] and not item['entity_refs']: missing.append('entity')
            if item['knowledge']:
                supported = {binding['entity_ref'] for binding in item.get('evidence', ())
                             if binding['chunk_id'] in self.knowledge_chunks}
                for ref in item['entity_refs'] or ['']:
                    if ref not in supported:
                        missing.append(f'{ref}/knowledge' if ref else 'knowledge')
            rows.append(dict(label=item['label'], complete=not missing, missing=missing))
        status = ('completed' if self.analysis or rows and all(row['complete'] for row in rows) else
                  'partial' if self.readings or self.knowledge_chunks else 'waiting')
        return dict(status=status, items=rows)

    def context(self):
        return dict(goal=self.goal, requirements=self.requirements, entities=list(self.entities.values()),
                    targets=[self.entities[ref] for ref in self.targets],
                    coverage=self.coverage(), note='上轮任务记录；对象身份可续用，字段事实本轮重新读取，当前用户修改优先。')


@dataclass(frozen=True)
class GroupAnalysis:
    """Only the scope and displayed order of an acknowledged public comparison."""
    source_id: str
    delivery: str
    speaker: str
    updated: float
    analysis: SongAnalysis
    sources: tuple[str, ...]


class TaskContexts:
    def __init__(self, *, clock=time.monotonic, window=900, capacity=1024):
        self.clock, self.window, self.capacity = clock, window, capacity
        self.tasks = OrderedDict()
        self.paused = {}
        self.topic_cutoffs = {}
        self.generations = OrderedDict()
        self.group_analyses = OrderedDict()

    @staticmethod
    def key(request):
        return tuple(request.scope.values()), request.user_id

    def sweep(self):
        now = self.clock()
        for key, ref in list(self.group_analyses.items()):
            if now - ref.updated >= min(300, self.window):
                self.group_analyses.pop(key, None)
        for tasks in (self.tasks, self.paused):
            for key, task in list(tasks.items()):
                if now - task.updated >= self.window: tasks.pop(key, None)
        for key, (_, _, updated) in list(self.topic_cutoffs.items()):
            if now - updated >= self.window: self.topic_cutoffs.pop(key, None)

    def topic_cutoff(self, request, valid_source, transition):
        if transition == 'switch': return request.message_id, request.timestamp_ms
        if transition == 'resume': return None
        key = self.key(request)
        cutoff = self.topic_cutoffs.get(key)
        if cutoff is None: return None
        mid, stamp, updated = cutoff
        if self.clock() - updated >= self.window or not valid_source(mid, stamp):
            self.topic_cutoffs.pop(key, None)
            return None
        return mid, stamp

    def last_analysis(self, request, valid_source):
        task = self.tasks.get(self.key(request))
        if (task and task.analysis and self.clock() - task.updated < self.window
                and len(task.source_messages) < 40
                and all(valid_source(mid, stamp) for mid, stamp in task.source_messages.items())):
            return task.analysis

    def close_group_analysis(self, request):
        self.group_analyses.pop(self.key(request)[0], None)

    def group_analysis(self, request):
        if request.kind == 'group':
            ref = self.group_analyses.get(self.key(request)[0])
            # A stand-alone song can be someone's personal drill. Only an
            # explicit comparison/ranking can be continued by another speaker.
            if (ref and self.clock() - ref.updated < min(300, self.window)
                    and (ref.speaker == request.user_id or len(ref.analysis.titles) != 1)):
                return ref

    def delivered_analysis(self, request, delivery, analysis, previous=None):
        if request.kind != 'group':
            return
        scope = self.key(request)[0]
        self.group_analyses.pop(scope, None)
        if not analysis or analysis.deck != Deck() or not analysis.picks:
            return
        sources = previous.sources if previous else ()
        if len(sources) >= 40:
            return
        self.group_analyses[scope] = GroupAnalysis(
            request.message_id, delivery, request.user_id, self.clock(), analysis,
            (*sources, request.message_id, delivery))
        while len(self.group_analyses) > self.capacity:
            self.group_analyses.popitem(last=False)

    def begin(self, request, valid_source, *, inherit=True, transition='', catalog_version=''):
        self.sweep()
        key = self.key(request)
        source = self.paused if transition == 'resume' and key in self.paused else self.tasks
        previous = source.get(key) if inherit and transition != 'switch' else None
        # ChatStore.read accepts 48 sources. Start a fresh plan after a long
        # exchange instead of silently dropping the provenance of old choices.
        if previous and len(previous.source_messages) >= 40:
            source.pop(key, None); previous = None
        if previous and not all(valid_source(mid, stamp) for mid, stamp in previous.source_messages.items()):
            source.pop(key, None); previous = None
        generation = self.generations.get(key, 0) + 1
        self.generations[key] = generation
        self.generations.move_to_end(key)
        while len(self.generations) > self.capacity:
            old, _ = self.generations.popitem(last=False)
            self.tasks.pop(old, None); self.paused.pop(old, None)
            self.topic_cutoffs.pop(old, None)
        task = deepcopy(previous) if previous else ResearchTask()
        task.revision = generation
        task.transition = transition
        task.readings = {}; task.knowledge_chunks.clear()
        for item in task.requirements:
            item.pop('evidence', None)
        if transition == 'switch':
            task.last_question = ''
            task.discovered_entities.clear()
            task.read_items.clear()
            task.open_gaps.clear()
        if catalog_version:
            if task.catalog_version != catalog_version:
                stale_refs = {
                    ref for ref, item in task.discovered_entities.items()
                    if item.get('kind') in CATALOG_ENTITY_KINDS
                }
                for ref in stale_refs:
                    task.discovered_entities.pop(ref, None)
                if stale_refs:
                    pinned = set(task.targets) | {
                        ref for item in task.requirements for ref in item.get('entity_refs', ())
                    }
                    for ref in stale_refs - pinned:
                        task.entities.pop(ref, None)
                catalog_tools = frozenset(('site_search', 'site_read', 'read_entity_fields', 'catalog_info'))
                task.read_items = [
                    item for item in task.read_items
                    if item.get('ref') not in stale_refs and item.get('tool') not in catalog_tools
                ]
            task.catalog_version = catalog_version
        task.source_messages[request.message_id] = request.timestamp_ms
        return task

    def commit(self, request, task, delivery):
        key = self.key(request)
        if self.generations.get(key) != task.revision: return False
        now = self.clock()
        if task.transition == 'switch':
            self.topic_cutoffs[key] = (request.message_id, request.timestamp_ms, now)
            previous = self.tasks.pop(key, None)
            if previous: self.paused[key] = previous
        elif task.transition == 'resume':
            self.topic_cutoffs.pop(key, None)
        elif key in self.topic_cutoffs:
            mid, stamp, updated = self.topic_cutoffs[key]
            if now - updated < self.window: self.topic_cutoffs[key] = (mid, stamp, now)
            else: self.topic_cutoffs.pop(key, None)
        if not task.goal and not task.analysis and not task.has_findings():
            previous = self.tasks.get(key)
            if previous and (previous.analysis or (
                    not previous.goal and previous.source_messages.keys() <= task.source_messages.keys())):
                self.tasks.pop(key, None)
            return False
        if task.transition == 'resume': self.paused.pop(key, None)
        saved = deepcopy(task)
        saved.last_question = _compact_text(saved.last_question, _MAX_QUESTION_CHARS)
        discovered_refs = list(saved.discovered_entities)[-_MAX_DISCOVERED_ENTITIES:]
        saved.discovered_entities = {ref: saved.discovered_entities[ref] for ref in discovered_refs}
        saved.read_items = saved.read_items[-_MAX_READ_ITEMS:]
        saved.open_gaps = saved.open_gaps[-_MAX_OPEN_GAPS:]
        retained = (
            set(saved.targets)
            | {ref for item in saved.requirements for ref in item['entity_refs']}
            | set(saved.discovered_entities)
        )
        saved.entities = {ref: identity for ref, identity in saved.entities.items() if ref in retained}
        saved.readings = {ref: values for ref, values in saved.readings.items() if ref in retained}
        saved.updated = now; saved.delivery = delivery
        self.tasks[key] = saved; self.tasks.move_to_end(key)
        while len(self.tasks) > self.capacity: self.tasks.popitem(last=False)
        return True

    def clear(self, scope, user_id=None, *, clear_topic=True):
        scope = tuple(scope.values()) if isinstance(scope, dict) else scope
        ref = self.group_analyses.get(scope)
        if ref is not None and (user_id is None or ref.speaker == user_id):
            self.group_analyses.pop(scope, None)
        for key in list(self.generations):
            if key[0] == scope and (user_id is None or key[1] == user_id):
                self.generations[key] += 1
                self.tasks.pop(key, None); self.paused.pop(key, None)
                if clear_topic: self.topic_cutoffs.pop(key, None)

    def status(self, scope):
        self.sweep()
        scope = tuple(scope.values()) if isinstance(scope, dict) else scope
        statuses = [task.coverage()['status'] for key, task in self.tasks.items()
                    if key[0] == scope and (task.goal or task.analysis)]
        return dict(active_tasks=len(statuses), waiting_tasks=statuses.count('waiting'),
                    partial_tasks=statuses.count('partial'), completed_tasks=statuses.count('completed'),
                    window_seconds=self.window)


def task_transition(question):
    text = re.sub(r'^(?:taki(?![a-z0-9_])|立希)[\s，,、：:]*', '', question.strip(), flags=re.I)
    if re.match(r'^(?:我们)?(?:先|来)?(?:换(?:一个|个)?(?:话题|问题)|聊点别的)', text):
        return 'switch'
    if re.match(r'^(?:我们)?(?:先)?(?:回到|接着聊)(?:刚才|上一个|之前)(?:的)?(?:话题|问题)', text):
        return 'resume'
    return ''


def entity_ref(kind, ident):
    return f'{kind}:{ident}'


def explicit_entities(repository, text):
    """Reuse the query lexicon for identities literally named in this request."""
    identities = {}
    support = bool(_SUPPORT_CUE.search(text))
    member = bool(_MEMBER_CUE.search(text))
    default_intents = (('song', 'card', 'support_card') if support and member
                       else ('song', 'support_card') if support else ('song', 'card'))
    # Keep punctuation and conjunctions inside a quoted title. Independent
    # clauses can each contain an exact match, even for a one-character song.
    boundary = r'(?:[和与與跟、，,。？?；;\n]|比[较較]|[对對]比|[换換]成|改成|\bvs\.?\b)(?![^《》\n]{0,96}》)'
    for part in re.split(boundary, text, maxsplit=24, flags=re.I)[:24]:
        if not part.strip(): continue
        if support and member:
            part_support = bool(_SUPPORT_CUE.search(part))
            part_member = bool(_MEMBER_CUE.search(part))
            part_intents = (('song', 'support_card') if part_support and not part_member
                            else ('song', 'card') if part_member and not part_support
                            else default_intents)
        else:
            part_intents = default_intents
        for intent in part_intents:
            anchor = find_anchor(intent, part, repository, explicit_card_ids=True)
            if anchor.entity is None or anchor.entity.kind not in RESOURCES: continue
            kind, ident = anchor.entity.kind, anchor.entity.value
            row = next((row for row in getattr(repository, RESOURCES[kind]) if row.id == ident), None)
            if row is not None:
                ref = entity_ref(kind, ident)
                identities[ref] = dict(ref=ref, kind=kind, id=ident, name=row.title)
    song_ids = {row['id'] for row in identities.values() if row['kind']=='song'}
    versions = named_song_versions(text, repository, anchored_ids=song_ids)
    if versions:
        # A literal title may have selected just the unqualified version first.
        identities = {ref:row for ref,row in identities.items() if row['kind']!='song'}
        for song in versions:
            ref = entity_ref('song', song.id)
            identities[ref] = dict(ref=ref, kind='song', id=song.id, name=song.title, band=song.band)
    return identities if len(identities) <= 4 else {}


def read_entity_fields(repository, identity, fields, difficulty=''):
    """Use the deterministic query entry for an identity already issued by the host."""
    kind, ident = identity['kind'], identity['id']
    values = {}; incomplete = set()
    if kind in ('card', 'support_card'):
        result = resolve_query(QuerySpec(kind, EntityRef(kind, ident)), repository)
        rows = result.catalog.cards if result.catalog else result.cards or result.support_cards
        card = next((row for row in rows if row.id == ident), None)
        if card:
            summary = dict(id=ident, title=card.title, character=card.character, rarity=card.rarity)
            bands = card.catalog.get('bands')
            if bands:
                summary['bands'] = list(bands)
            elif getattr(card, 'band', ''):
                summary['bands'] = [card.band]
            if 'just_window_expand' in card.catalog and card.catalog['just_window_expand'] is not None:
                summary['just_window_expand'] = card.catalog['just_window_expand']
            values['summary'] = summary
            values['color'] = card.card_type
            if card.catalog.get('source') == 'haneoka' or any((card.performance, card.technic, card.visual)):
                scale = 100 if kind == 'support_card' else 1
                values['attributes'] = dict(performance=card.performance / scale, technic=card.technic / scale,
                    visual=card.visual / scale, unit='percent' if scale == 100 else 'points', state='满级基础值')
            if card.skills:
                values['skills'] = [dict(kind=s.kind, name=s.name, description=s.description,
                    localized=s.localized, levels=card.catalog.get('skill_levels', [])[index]
                    if index < len(card.catalog.get('skill_levels', [])) else []) for index, s in enumerate(card.skills)]
                if not card.catalog.get('skill_index_complete', card.catalog.get('detail_loaded', False)): incomplete.add('skills')
    else:
        for name in dict.fromkeys('level' if f == 'play_level' else f for f in fields):
            if name in ('skills', 'attributes'): continue
            spec = QuerySpec('song', EntityRef('song', ident)) if name == 'summary' else QuerySpec(
                'chart', difficulty=difficulty, display_name=str(ident), field=name)
            result = resolve_query(spec, repository)
            if result.status != 'success': continue
            song = next((row for row in result.songs if row.id == ident), None)
            if song is None and result.chart: song = result.chart[0]
            if song is None: continue
            if name == 'summary': values[name] = dict(id=ident, title=song.title, band=song.band)
            elif name == 'notes':
                values[name] = {chart.difficulty: chart.notes for chart in result.chart[1] if chart.notes is not None}
                if len(values[name]) != len(result.chart[1]):
                    incomplete.add(name)
            elif name == 'level':
                if repository.metadata.get('data_source') != 'haneoka':
                    continue
                levels = {c.difficulty: c.level for c in result.chart[1] if type(c.level) is int and 0 < c.level < 100}
                if levels:
                    values['level'] = values['play_level'] = levels
                if len(levels) != len(result.chart[1]):
                    incomplete.update(('level', 'play_level'))
            elif name == 'difficulties': values[name] = [chart.difficulty for chart in song.charts]
            elif song.traits: values[name] = getattr(song.traits, name)
    selected = {name: values[name] for name in fields if name in values}
    missing = [name for name in fields if name not in selected or name in incomplete]
    result = dict(entity_ref=entity_ref(kind, ident), fields=selected, missing_fields=missing,
                  difficulty=difficulty,status='ok' if not missing else 'partial' if selected else 'not_available')
    if 'level' in selected and 'play_level' not in fields:
        result['play_level'] = values['level']
    return result
