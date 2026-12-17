# L3: Bounded, best-effort observation store. Never grants delivery permission.
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from ..domain.chat import PERSONA_VERSION


_CHAT_OUTCOME_EVENTS = ('control', 'decision', 'error', 'finished')
_PERSONA_FALLBACKS = ('story_not_configured', 'approval_missing', 'current_missing',
                      'revision_mismatch', 'source_withdrawn', 'persona_withdrawn')
_PROVIDER_CONTEXT_COUNTS = {'current', 'observed', 'history', 'delivered', 'summary',
                            'quote_previews', 'referenced_display', 'images', 'tool_results', 'visible_replies'}
_PROVIDER_CONTEXT_CUTS = {'addressed_input_limit', 'input_limit', 'observation_gap', 'image_boundary',
                          'standalone_question', 'quote_focus', 'topic_boundary', 'selection',
                          'history_budget', 'expired'}
# A prepared reply's closure comes from the terminal event and platform receipt.
_CHAT_OUTCOME_COLUMNS = ', '.join(
    f"""(SELECT data FROM chat_events WHERE request_id=requests.id AND kind='{kind}'
        AND ('{kind}'='finished' OR requests.parts IS NULL OR requests.parts='[]')
        ORDER BY id DESC LIMIT 1) AS last_{kind}"""
    for kind in _CHAT_OUTCOME_EVENTS
)


class Diagnostics:
    """One backend writer; explicitly degraded on storage failure, without ledger changes."""

    def __init__(self, path, *, enabled=True):
        self.db = None
        self.reason = None
        self.dropped = 0
        self.next_cleanup = 0
        if not enabled:
            self.reason = 'diagnostics_disabled'
            return
        try:
            self.db = sqlite3.connect(Path(path), timeout=0)
            self.db.row_factory = sqlite3.Row
            self.db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS requests(
                    id TEXT PRIMARY KEY, delivery TEXT UNIQUE, epoch TEXT, created REAL,
                    scope TEXT, group_id TEXT, commands TEXT, parts TEXT);
                CREATE INDEX IF NOT EXISTS diagnostic_created ON requests(created);
                CREATE TABLE IF NOT EXISTS request_billing(
                    request_id TEXT PRIMARY KEY REFERENCES requests(id) ON DELETE CASCADE,
                    billing_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS spans(
                    event_id TEXT PRIMARY KEY, request_id TEXT REFERENCES requests(id) ON DELETE CASCADE,
                    kind TEXT, position INTEGER, attempt TEXT, duration_ms REAL, observed_at REAL);
                CREATE INDEX IF NOT EXISTS diagnostic_spans_request ON spans(request_id);
                CREATE TABLE IF NOT EXISTS span_results(
                    event_id TEXT PRIMARY KEY REFERENCES spans(event_id) ON DELETE CASCADE,
                    outcome TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS chat_events(
                    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL, data TEXT NOT NULL, observed_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS diagnostic_chat_request ON chat_events(request_id);
                CREATE TABLE IF NOT EXISTS provider_chat_events(
                    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
                    after_event_id INTEGER NOT NULL, data TEXT NOT NULL, observed_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS diagnostic_provider_request ON provider_chat_events(request_id);
                CREATE TABLE IF NOT EXISTS conversation_events(
                    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL, group_id TEXT NOT NULL,
                    kind TEXT NOT NULL, data TEXT NOT NULL, observed_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS diagnostic_conversation_group
                    ON conversation_events(group_id,observed_at);
                PRAGMA foreign_keys=ON;
            ''')
        except (OSError, sqlite3.Error):
            self.reason = 'diagnostics_storage_unavailable'
            if self.db is not None:
                self.db.close()
            self.db = None

    def write(self, operation):
        if self.db is None:
            self.dropped += 1
            return False
        try:
            with self.db:
                operation(self.db)
            return True
        except (sqlite3.Error, ValueError, TypeError):
            self.reason = 'diagnostics_write_failed'
            self.dropped += 1
            return False

    def admitted(self, request, delivery, epoch, now, commands, *, billing_id=None):
        def save(db):
            db.execute('DELETE FROM requests WHERE created<?', (now-86400,))
            db.execute('''DELETE FROM requests WHERE id IN
                (SELECT id FROM requests ORDER BY created DESC,id DESC LIMIT -1 OFFSET 4095)''')
            db.execute('INSERT OR IGNORE INTO requests VALUES(?,?,?,?,?,?,?,NULL)',
                       (request.request_id, delivery, epoch, now, request.kind,
                        request.conversation_id if request.kind == 'group' else None,
                        json.dumps(commands)))
            if billing_id is not None:
                db.execute('INSERT OR IGNORE INTO request_billing VALUES (?,?)',(request.request_id,billing_id))
        return self.write(save)

    def expire(self, now):
        if self.db is None or now < self.next_cleanup:return
        self.next_cleanup=now+60
        def clean(db):
            db.execute('DELETE FROM requests WHERE created<?',(now-86400,))
            db.execute('DELETE FROM conversation_events WHERE observed_at<?',(now-86400,))
        self.write(clean)

    @staticmethod
    def chat_metadata(kind, data):
        if kind=='persona':
            if set(data)!={'reason','persona_version'}:
                raise ValueError('chat_persona_data')
            reason,version=data['reason'],data['persona_version']
            if reason=='approved':
                if not (isinstance(version,str) and re.fullmatch('[0-9a-f]{64}',version)):
                    raise ValueError('chat_persona_data')
            elif reason not in _PERSONA_FALLBACKS or version!=PERSONA_VERSION:
                raise ValueError('chat_persona_data')
            return json.dumps(data)
        if kind=='provider_chat':
            patterns = {'attempt_id': r'[0-9a-f]{32}', 'model': r'[A-Za-z0-9][A-Za-z0-9_./:-]{0,119}',
                        'profile_version': r'[A-Za-z0-9_.:-]{1,80}', 'template_version': r'agent-chat/[0-9]{1,3}'}
            choices = {'trigger': ('command','ask','quoted_reply','button','observation','proactive'),
                       'entry': ('addressed','continuation','proactive','lightweight','proactive_image','public_search'),
                       'stage': ('decision','decision_and_generation','generation','tools_available','lookup'),
                       'transport': ('native','hermes'), 'provider': ('deepseek','openai','openrouter'),
                       'wire_profile': ('openai-responses-v1','deepseek-chat-v1','openai-chat-v1','openrouter-chat-v1'),
                       'reasoning_effort': (None,'none','minimal','low','medium','high','xhigh','max'),
                       'persona_reason': (*_PERSONA_FALLBACKS,'approved','not_used')}
            bounds = {'input_bound': 65536, 'input_limit': 65536, 'output_limit': 8192}
            if (set(data) != patterns.keys() | choices.keys() | bounds.keys() | {'context','cuts','persona_version'}
                    or any(not isinstance(data[key], str) or not re.fullmatch(pattern, data[key])
                           for key, pattern in patterns.items())
                    or any(data[key] not in allowed for key, allowed in choices.items())
                    or any(type(data[key]) is not int or not 1 <= data[key] <= limit for key, limit in bounds.items())
                    or not isinstance(data['context'], dict) or set(data['context']) != _PROVIDER_CONTEXT_COUNTS
                    or any(type(value) is not int or not 0 <= value <= 1000 for value in data['context'].values())
                    or not isinstance(data['cuts'], list) or len(data['cuts']) > len(_PROVIDER_CONTEXT_CUTS)
                    or any(not isinstance(cut, str) or cut not in _PROVIDER_CONTEXT_CUTS for cut in data['cuts'])):
                raise ValueError('chat_provider_data')
            reason, version = data['persona_reason'], data['persona_version']
            if reason == 'not_used':
                if version is not None:
                    raise ValueError('chat_provider_data')
            else:
                Diagnostics.chat_metadata('persona', dict(reason=reason, persona_version=version))
            return json.dumps(data)
        if kind=='reply_ready' and not data:
            return '{}'
        if kind=='attempt_timing':
            offsets={'claim_start_ms','claim_done_ms','permit_wait_ms','permit_granted_ms',
                     'http_start_ms','http_done_ms','attempt_done_ms'}
            if (not {'attempt_id','lane','attempt_done_ms'} <= set(data) <= offsets|{'attempt_id','lane'}
                    or data['lane'] not in ('ordinary','continuation','evidence','named')
                    or not isinstance(data['attempt_id'],str) or not re.fullmatch('[0-9a-f]{32}',data['attempt_id'])
                    or any(type(data[key]) is not int or not 0<=data[key]<=3600000 for key in offsets & data.keys())):
                raise ValueError('chat_attempt_timing_data')
            return json.dumps(data)
        if kind=='attempt_stage':
            if (set(data)!={'attempt_id','stage'} or data['stage'] not in ('decision','generation')
                    or not isinstance(data['attempt_id'],str) or not re.fullmatch('[0-9a-f]{32}',data['attempt_id'])):
                raise ValueError('chat_attempt_stage_data')
            return json.dumps(data)
        if kind=='transport':
            required={'stage','name','elapsed_ms','proxied','headers_received'}
            timing={'elapsed_ms','dns_ms','first_tls_failure_ms','tcp_ms','proxy_connect_ms','tls_ms',
                    'connect_ms','upload_ms','request_sent_ms','wait_headers_ms','read_ms'}
            optional=timing|{'tls_failed_before_send','http_status','http_version','provider_request_id','attempt_id','input_images','model_stage'}
            if (not required<=set(data) or not set(data)<=required|optional
                    or data['stage'] not in ('connect','proxy_connect','tls','dns','upload','wait_headers','read_body','complete')
                    or data['name'] not in ('none','interrupted','cancelled','disconnected','timeout','connect','transport','response_too_large')
                    or any(type(data[k]) is not bool for k in ('proxied','headers_received'))
                    or 'tls_failed_before_send' in data and data['tls_failed_before_send'] is not True
                    or any(type(data[k]) is not int or not 0<=data[k]<=3600000 for k in timing&set(data))
                    or 'input_images' in data and (type(data['input_images']) is not int or not 0<=data['input_images']<=3)
                    or 'model_stage' in data and data['model_stage'] not in ('model','decision','generation')
                    or 'http_status' in data and (type(data['http_status']) is not int or not 100<=data['http_status']<=599)
                    or 'http_version' in data and data['http_version'] not in ('HTTP/1.1','HTTP/2')
                    or 'attempt_id' in data and not (isinstance(data['attempt_id'],str) and re.fullmatch('[0-9a-f]{32}',data['attempt_id']))
                    or 'provider_request_id' in data and not (isinstance(data['provider_request_id'],str) and re.fullmatch(
                        r'req_[A-Za-z0-9_-]{1,96}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',data['provider_request_id']))):
                raise ValueError('chat_transport_data')
            return json.dumps(data)
        if kind=='evidence':
            allowed={
                'catalog_info': ('not_available','no_results','partial','ok'),
                'story_registry': ('story_not_configured','registered'),
                'story_premise': ('provided',),
                'story_search': ('prepared','not_available','source_unavailable','no_results','ok','budget_exhausted'),
                'story_read': ('prepared','not_available','source_unavailable','no_results','ok','budget_exhausted','result_in_context'),
                'quote_image': ('paired','unpaired','loaded','unavailable'),
            }
            if set(data)!={'action','status'} or not isinstance(data['action'],str) or data['status'] not in allowed.get(data['action'],()):
                raise ValueError('chat_evidence_data')
            return json.dumps(data)
        if kind not in ('context','image','tool','decision','error','finished','control','task','research'):
            raise ValueError('chat_event_kind')
        fields={'messages','assistant_messages','image_markers','input_images','vision_approved','image_detail',
                'automatic','loaded_images','status','name','decision','model_attempts','delivered',
                'action','total','completed','entities','elapsed_ms','task_missing','research_fallback','evidence_route',
                'source','reason','stage','continuation','window_seconds',
                'input_required','input_limit','system_bytes','tool_bytes'}
        budget_fields={'hour_limit_micro','day_limit_micro','hour_cost_micro','day_cost_micro',
                       'hour_known_micro','hour_unknown_micro','hour_reserved_micro','unknown_cost_micro',
                       'requested_cost_micro','available_cost_micro','controller_cost_micro',
                       'controller_before_micro','controller_after_micro',
                       'day_known_micro','day_unknown_micro','day_reserved_micro','day_carry_micro',
                       'day_released_micro','day_unreleased_micro','day_paced_available_micro',
                       'risk_limit_micro','risk_unknown_micro','risk_reserved_micro','risk_available_micro','risk_warning','risk_round_micro'}
        fields |= budget_fields
        codes={'status','name','decision','image_detail','action','source','reason','stage','evidence_route'}
        if 'image_detail' in data and data['image_detail'] not in ('none','low','high'):
            raise ValueError('chat_event_data')
        if not set(data)<=fields or any(not (
                (type(value) is int and 0<=value<=10**12) if key in budget_fields else
                (type(value) is bool or type(value) is int and 0<=value<=10**6
                 or key in codes and isinstance(value,str) and re.fullmatch('[a-z_]{1,64}',value))
                ) for key,value in data.items()):
            raise ValueError('chat_event_data')
        return json.dumps(data)

    def chat_event(self, request_id, kind, now, **data):
        """Bounded operational metadata; never accepts dialogue, URLs or tool arguments."""
        def save(db):
            payload=self.chat_metadata(kind,data)
            if kind == 'provider_chat':
                if db.execute('SELECT count(*) FROM provider_chat_events WHERE request_id=?',(request_id,)).fetchone()[0]>=6:
                    self.dropped+=1
                    return
                db.execute('''INSERT INTO provider_chat_events(request_id,after_event_id,data,observed_at)
                    SELECT ?,COALESCE(MAX(id),0),?,? FROM chat_events WHERE request_id=?''',
                    (request_id,payload,now,request_id))
                return
            event_id = None
            if db.execute('SELECT count(*) FROM chat_events WHERE request_id=?',(request_id,)).fetchone()[0]>=32:
                self.dropped+=1
                if kind in ('evidence','attempt_timing','reply_ready'):
                    return
                # Replacing the newest row must not reuse a provider detail's ordering anchor.
                event_id = db.execute('SELECT COALESCE(MAX(id),0)+1 FROM chat_events').fetchone()[0]
                if not db.execute('''DELETE FROM chat_events WHERE id=(
                        SELECT id FROM chat_events WHERE request_id=? AND kind IN ('evidence','attempt_timing','reply_ready')
                        ORDER BY CASE WHEN kind='evidence' THEN 1 ELSE 0 END,id LIMIT 1)''',(request_id,)).rowcount:
                    return
            db.execute('INSERT INTO chat_events(id,request_id,kind,data,observed_at) VALUES(?,?,?,?,?)',
                       (event_id,request_id,kind,payload,now))
        return self.write(save)

    def conversation_event(self, request_id, group_id, kind, now, **data):
        """Record a decision before admission, without creating a delivery or retaining its message."""
        def save(db):
            payload=self.chat_metadata(kind,data)
            db.execute('DELETE FROM conversation_events WHERE observed_at<?',(now-86400,))
            db.execute('''DELETE FROM conversation_events WHERE id IN
                (SELECT id FROM conversation_events ORDER BY observed_at DESC,id DESC LIMIT -1 OFFSET 4095)''')
            db.execute('INSERT INTO conversation_events(request_id,group_id,kind,data,observed_at) VALUES(?,?,?,?,?)',
                       (request_id,group_id,kind,payload,now))
        return self.write(save)

    def group_events(self, group_id, *, limit=50):
        """Newest scoped decisions and admitted execution events; contains metadata only."""
        if self.db is None:return []
        try:
            rows=self.db.execute('''SELECT request_id,kind,data,observed_at FROM (
                SELECT e.request_id,e.kind,e.data,e.observed_at FROM chat_events e
                JOIN requests r ON r.id=e.request_id WHERE r.group_id=? AND e.kind<>'provider_chat'
                UNION ALL
                SELECT request_id,kind,data,observed_at FROM conversation_events WHERE group_id=?
                ) ORDER BY observed_at DESC LIMIT ?''',(group_id,group_id,max(1,min(limit,100))))
            return [dict(request_id=row['request_id'],kind=row['kind'],data=json.loads(row['data']),
                         observed_at=row['observed_at']) for row in rows]
        except (sqlite3.Error,ValueError,TypeError):
            self.reason='diagnostics_read_failed'
            return []

    def prepared(self, request_id, parts):
        data = [{'position': i, 'kind': 'image' if p.image else 'text',
                 'command_index': p.command_index,
                 'parse_origin': p.parse_origin, 'processing_route': p.processing_route,
                 'fallback_available': bool(p.image and p.text),
                 'business_status': p.business_status or 'unknown'} for i, p in enumerate(parts)]
        def save(db):
            row = db.execute('SELECT commands FROM requests WHERE id=?',(request_id,)).fetchone()
            if row:
                commands = json.loads(row[0])
                for part in data:
                    index = part['command_index']
                    if index is not None and 0 <= index < len(commands):
                        commands[index].update(parse_origin=part['parse_origin'],processing_route=part['processing_route'])
                db.execute('UPDATE requests SET parts=?,commands=? WHERE id=?',(json.dumps(data),json.dumps(commands),request_id))
        return self.write(save)

    def outcomes(self, request_id, outcomes):
        def save(db):
            row = db.execute('SELECT commands FROM requests WHERE id=?', (request_id,)).fetchone()
            if row:
                commands = json.loads(row[0])
                for command, outcome in zip(commands, outcomes):
                    command['outcome'] = outcome
                db.execute('UPDATE requests SET commands=? WHERE id=?', (json.dumps(commands), request_id))
        return self.write(save)

    def span(self, event_id, request_id, kind, duration_ms, now, position=None, attempt=None, outcome='unknown'):
        def save(db):
            if db.execute('SELECT 1 FROM spans WHERE event_id=?', (event_id,)).fetchone():
                return
            if db.execute('SELECT count(*) FROM spans WHERE request_id=?', (request_id,)).fetchone()[0] >= 32:
                self.dropped += 1
                return
            db.execute('INSERT INTO spans VALUES(?,?,?,?,?,?,?)',
                       (event_id, request_id, kind, position, attempt, duration_ms, now))
            db.execute('INSERT INTO span_results VALUES(?,?)', (event_id,outcome))
        return self.write(save)

    def event_signature(self, event_id):
        if self.db is None:
            return None
        try:
            row = self.db.execute('''SELECT request_id,kind,position,attempt,duration_ms,
                COALESCE(outcome,'unknown') FROM spans LEFT JOIN span_results USING(event_id)
                WHERE event_id=?''', (event_id,)).fetchone()
            return tuple(row) if row else None
        except sqlite3.Error:
            self.reason = 'diagnostics_read_failed'
            return None

    def read(self, request_id):
        if self.db is None:
            return None
        try:
            row = self.db.execute('SELECT * FROM requests WHERE id=?', (request_id,)).fetchone()
            if row is None:
                return None
            result = dict(row)
            billing = self.db.execute('SELECT billing_id FROM request_billing WHERE request_id=?',(request_id,)).fetchone()
            if billing is not None:
                result['billing_id'] = billing['billing_id']
            result['commands'] = json.loads(result['commands'])
            result['parts'] = json.loads(result['parts']) if result['parts'] is not None else None
            result['spans'] = [dict(s) for s in self.db.execute(
                '''SELECT kind,position,attempt,duration_ms,observed_at,COALESCE(outcome,'unknown') AS outcome
                   FROM spans LEFT JOIN span_results USING(event_id) WHERE request_id=? ORDER BY observed_at,event_id''', (request_id,))]
            result['chat_events'] = [dict(kind=s['kind'],data=json.loads(s['data']),observed_at=s['observed_at'])
                for s in self.db.execute('''SELECT kind,data,observed_at FROM (
                    SELECT kind,data,observed_at,id AS event_order,0 AS detail_order FROM chat_events WHERE request_id=?
                    UNION ALL
                    SELECT 'provider_chat',data,observed_at,after_event_id,id FROM provider_chat_events WHERE request_id=?
                    ) ORDER BY event_order,detail_order''',(request_id,request_id))]
            result['last_chat_events'] = {e['kind']: e['data'] for e in result['chat_events']
                                          if e['kind'] in _CHAT_OUTCOME_EVENTS}
            return result
        except (sqlite3.Error, ValueError, TypeError):
            self.reason = 'diagnostics_read_failed'
            return None

    def groups(self, since):
        if self.db is None:
            return []
        try:
            return [dict(row) for row in self.db.execute('''SELECT group_id,max(created) AS last_seen,
                count(*) AS accepted_requests FROM requests WHERE group_id IS NOT NULL AND created>=?
                GROUP BY group_id ORDER BY group_id LIMIT 128''', (since,))]
        except sqlite3.Error:
            self.reason = 'diagnostics_read_failed'
            return []

    def summaries(self):
        if self.db is None:
            return {}
        try:
            result = {}
            for row in self.db.execute(f"SELECT id,scope,group_id,commands,parts,{_CHAT_OUTCOME_COLUMNS} FROM requests"):
                events = {kind: json.loads(row[f'last_{kind}']) for kind in _CHAT_OUTCOME_EVENTS
                          if row[f'last_{kind}'] is not None}
                result[row['id']] = {'scope': row['scope'], 'group_id': row['group_id'],
                    'commands': json.loads(row['commands']), 'last_chat_events': events,
                    'chat_failed': 'error' in events,
                    'parts': json.loads(row['parts']) if row['parts'] is not None else None}
            return result
        except (sqlite3.Error, ValueError, TypeError):
            self.reason = 'diagnostics_read_failed'
            return {}

    def health(self):
        return {'availability': 'partial' if self.reason or self.dropped else 'available',
                'reason_code': self.reason, 'dropped_events': self.dropped,
                'retention_seconds': 86400, 'request_capacity': 4096, 'spans_per_request': 32,
                'chat_events_per_request': 32, 'conversation_event_capacity':4096,
                'cleanup_interval_seconds': 60}

    def close(self):
        if self.db is not None:
            self.db.close()
