# L3: Knowledge authority, durable revocation floors, hybrid/lexical retrieval and guarded evidence.
# Pos: Application knowledge lifecycle; see ../../L2-Application.md.
# Effects: Local Markdown/approval reads, single-owner SQLite and explicit confirmed imports; no network/QQ/model generation.
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from ..domain.knowledge import EvidenceLease, KnowledgeError, KnowledgeScope, Retrieval, SemanticEncoder
from ..query.knowledge_retrieval import (SemanticBuildError, add_vectors, bounded, build_lexical_index,
    checked_vector, complete_sections, evidence_json, normalized, rank, split_document)
from ..sources.knowledge_files import (canonical, decode_json, digest, eligible, parse_approvals,
    require, safe_path, scan_directory)

from ..sources.knowledge_native import NativeKnowledgeScan

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DocumentRead(Retrieval):
    total_chunks: int = 0
    offset: int = 0
    has_more: bool = False
    sections: tuple[str, ...] = ()

    @property
    def message(self) -> str:
        if self.code == 'scope_mismatch':
            return '该资料不适用于当前区服、版本或日期范围。'
        return super().message


def _chunk_section(chunk):
    parts = chunk.chunk_id.rsplit(':', 3)
    sec_tag = parts[-3] if len(parts) >= 4 else ''
    headings = [line.lstrip('#').strip() for line in chunk.text.splitlines() if line.startswith('#')]
    return sec_tag, ' / '.join(headings)


class KnowledgeService:
    def __init__(self, root: Path, state: Path, encoder: SemanticEncoder, *, clock=time.time):
        self.root, self.state_path, self.encoder, self.clock = root.resolve(), state.resolve(), encoder, clock
        self.lock = threading.RLock()
        self.build_lock = threading.Lock()
        self.owner = None
        self.state_owner = None
        self.db = None
        self.authority = {'schema': 1, 'manifest': None, 'history': {}, 'blocked': {}}
        self.allowed = {}
        self.index = ()
        self.index_revision = None
        self.index_mode = None
        self.approved_set_revision = ''
        self.available = False
        self.observed_at = None
        self.issues = ()
        self.error = None
        self.index_error = None
        self.last_build = None
        self.signature = None
        self.pending_authority = None
        self.native_scan = NativeKnowledgeScan.configured(self.root)
        try:
            require(not self.state_path.is_relative_to(self.root), 'knowledge_state_inside_content')
            self.root.mkdir(parents=True, exist_ok=True)
            self.owner = claim_file(self.root / '.knowledge.lock')
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_owner = claim_file(self.state_path.with_suffix('.lock'))
            self.db = sqlite3.connect(self.state_path, check_same_thread=False)
            self.db.execute('PRAGMA synchronous=FULL')
            self.db.execute('CREATE TABLE IF NOT EXISTS authority (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)')
            self.db.execute('CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            self.db.execute('CREATE TABLE IF NOT EXISTS index_state (id INTEGER PRIMARY KEY CHECK(id=1), revision TEXT NOT NULL)')
            row = self.db.execute('SELECT value FROM authority WHERE id=1').fetchone()
            if row:
                value = decode_json(row[0])
                require(isinstance(value, dict) and value.get('schema') == 1
                        and isinstance(value.get('history'), dict) and isinstance(value.get('blocked'), dict)
                        and 'manifest' in value, 'knowledge_authority_schema')
                if value['manifest'] is not None:
                    parse_approvals(value['manifest'])
                for doc_id, entry in value['history'].items():
                    parsed = parse_approvals({'schema': 'taki-knowledge-approvals/1',
                        'revision': entry['approval_revision'], 'approved': [entry], 'revoked': []})
                    require(parsed.approved[0].id == doc_id, 'knowledge_authority_id')
                for doc_id, floor in value['blocked'].items():
                    require(doc_id in value['history'] and type(floor) is int and floor >= 0, 'knowledge_authority_floor')
                self.authority = value
            self.db.commit()
        except (OSError, sqlite3.Error, KnowledgeError, KeyError, TypeError):
            self.close()
            self.error = 'knowledge_state_unavailable'
            logger.error('Knowledge unavailable code=%s', self.error)

    def close(self):
        with self.lock:
            self.available = False
            self.native_scan = None
            if self.db is not None:
                self.db.close()
                self.db = None
            if self.owner is not None:
                self.owner.close()
                self.owner = None
            if self.state_owner is not None:
                self.state_owner.close()
                self.state_owner = None

    def persist(self, authority):
        require(self.db is not None, 'knowledge_state_unavailable')
        # State is committed before publishing the new allow set in memory.
        try:
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO authority VALUES (1, ?)', (canonical(authority),))
        except sqlite3.Error:
            self.pending_authority = authority
            self.available = False
            raise
        self.authority = authority
        self.pending_authority = None

    def transition(self, scan):
        current = scan.manifest
        previous = parse_approvals(self.authority['manifest']) if self.authority['manifest'] is not None else None
        if previous is not None:
            require(current.revision >= previous.revision, 'approval_revision_rollback')
            require(current.revision != previous.revision or current.digest == previous.digest, 'approval_same_revision_changed')
            require(set(previous.revoked) <= set(current.revoked), 'revocation_tombstone_removed')
        history = dict(self.authority['history'])
        for approval in current.approved:
            old = history.get(approval.id)
            if previous is not None and old != asdict(approval):
                require(approval.approval_revision > previous.revision, 'approval_requires_new_revision')
            if old is not None and old != asdict(approval):
                require(approval.approval_revision > old['approval_revision']
                        and approval.confirmation_ref != old['confirmation_ref'], 'approval_requires_new_confirmation')
            history[approval.id] = asdict(approval)
        return {'schema': 1, 'manifest': decode_json(scan.manifest_text),
                'history': history, 'blocked': dict(self.authority['blocked'])}

    def publish_allowed(self, allowed):
        self.allowed = allowed
        self.approved_set_revision = str(self.authority['manifest']['revision'])+':'+digest(canonical(
            [asdict(a) for _, a in sorted(allowed.values(), key=lambda pair: pair[0].id)]))
        self.available = True
        self.error = None
        self.observed_at = self.clock()

    def observe(self):
        with self.lock:
            if self.db is None:
                return self.status()
            try:
                if self.pending_authority is not None:
                    self.persist(self.pending_authority)
                scan = (self.native_scan.observe(scan_directory) if self.native_scan else
                        scan_directory(self.root))
                authority = self.transition(scan)
                selected = eligible(scan)
                # All previously known approvals that disappeared or stopped
                # matching become durable floors, including file edits/deletes.
                for doc_id, entry in authority['history'].items():
                    pair = selected.get(doc_id)
                    if pair is None:
                        authority['blocked'][doc_id] = max(authority['blocked'].get(doc_id, 0), entry['approval_revision'])
                selected = {k: pair for k, pair in selected.items()
                            if pair[1].approval_revision > authority['blocked'].get(k, 0)}
                if authority != self.authority:
                    self.persist(authority)
                self.publish_allowed(selected)
                self.issues = scan.issues
            except (OSError, sqlite3.Error, KnowledgeError) as exc:
                self.available = False
                self.error = str(exc) if isinstance(exc, KnowledgeError) else 'knowledge_observation_failed'
                logger.error('Knowledge unavailable code=%s', self.error)
            return self.status()

    def watch(self):
        """One-second stat polling; refresh also scans bytes every 30 seconds."""
        try:
            signature = []
            for directory, dirs, names in os.walk(self.root, followlinks=False):
                for name in dirs:
                    safe_path(self.root, (Path(directory)/name).relative_to(self.root).as_posix())
                for name in names:
                    if name == 'approvals.json' or name.lower().endswith('.md'):
                        relative = (Path(directory)/name).relative_to(self.root).as_posix()
                        path = safe_path(self.root, relative)
                        stat = path.stat()
                        signature.append((relative, stat.st_mtime_ns, stat.st_size))
                        require(len(signature) <= 1001, 'knowledge_library_size')
            signature = tuple(sorted(signature))
        except (OSError, KnowledgeError):
            return self.observe()
        if signature != self.signature:
            self.signature = signature
            return self.observe()
        return self.status()

    def refresh(self):
        self.observe()
        self.rebuild()
        return self.status()

    def rebuild(self):
        with self.build_lock:
            with self.lock:
                if not self.available:
                    return self.status()
                version, selected = self.approved_set_revision, tuple(self.allowed.values())
                if self.index_revision == version and self.index_mode == 'hybrid':
                    return self.status()
                lexical = self.index if self.index_revision == version else None
                try:
                    cached = {k: decode_json(v) for k, v in self.db.execute('SELECT key, value FROM vectors')}
                except (sqlite3.Error, KnowledgeError):
                    self.index_error = 'knowledge_vector_cache_invalid'
                    return self.status()
            try:
                if lexical is None:
                    lexical = build_lexical_index(selected)
                mode, error = 'hybrid', None
                try:
                    index, vectors, count = add_vectors(lexical, self.encoder, cached)
                except SemanticBuildError as exc:
                    # Only rebuilds of the observed allow set can use this path.
                    index, count = lexical, 0
                    mode, error = 'lexical', str(exc)
                with self.lock:
                    self.observe()
                    require(self.available and self.approved_set_revision == version, 'knowledge_candidate_superseded')
                    if mode == 'hybrid':
                        with self.db:
                            self.db.execute('DELETE FROM vectors')
                            self.db.executemany('INSERT INTO vectors VALUES (?, ?)', [(k, canonical(v)) for k, v in vectors.items()])
                            self.db.execute('INSERT OR REPLACE INTO index_state VALUES (1, ?)', (version,))
                    if self.index_revision != version or self.index_mode != mode:
                        self.last_build = {'at': self.clock(), 'encoded_chunks': count,
                                           'chunks': len(index), 'revision': version}
                    self.index, self.index_revision, self.index_mode = index, version, mode
                    self.index_error = error
                if error:
                    logger.warning('Knowledge index using lexical fallback code=%s', error)
            except Exception as exc:
                # Encoder/native-runtime failures must not interrupt ordinary
                # queries. Old index remains subject to the current allow set.
                self.index_error = str(exc) if isinstance(exc, KnowledgeError) else 'knowledge_index_build_failed'
                logger.error('Knowledge index unavailable code=%s', self.index_error)
            return self.status()

    def status(self):
        with self.lock:
            return {'code': ('unavailable' if not self.available else 'empty' if not self.allowed else
                             'ready' if self.index_revision == self.approved_set_revision else 'index_pending'),
                    'approved_set_revision': self.approved_set_revision, 'index_revision': self.index_revision,
                    'index_mode': self.index_mode,
                    'observed_at': self.observed_at, 'approved_documents': len(self.allowed) if self.available else 0,
                    'indexed_chunks': len(self.index), 'error': self.error, 'index_error': self.index_error,
                    'issues': self.issues, 'last_build': self.last_build, 'encoder': self.encoder.identity}

    def retrieve(self, query: str, scope: KnowledgeScope, approved_set_revision: str, limit=6, *,
                 max_chars=6000, focus_query=None, prioritize_adjacent=False, document_ids=None) -> Retrieval:
        return self.retrieve_scopes(query, (scope,), approved_set_revision, limit,
                                    max_chars=max_chars, focus_query=focus_query,
                                    prioritize_adjacent=prioritize_adjacent, document_ids=document_ids)[0]

    def retrieve_scopes(self, query, scopes, approved_set_revision, limit=6, *,
                        max_chars=6000, focus_query=None, prioritize_adjacent=False, document_ids=None,
                        rank_scopes=False):
        """Keep separate proofs. Chat may present groups in first-hit order."""
        scopes = tuple(dict.fromkeys(scopes))
        require(bool(scopes), 'knowledge_scope_missing')
        require(isinstance(query, str) and 0 < len(query.strip()) <= 500, 'knowledge_query_size')
        require(focus_query is None or isinstance(focus_query,str) and 0 < len(focus_query.strip()) <= 500, 'knowledge_query_size')
        bounded((), limit, max_chars)
        self.observe()
        with self.lock:
            version = self.approved_set_revision
            today = datetime.fromtimestamp(self.clock(), timezone.utc).date().isoformat()
            def response(code, chunks=(), mode=None):
                selected = {}
                for chunk in chunks:
                    scope = next(s for s in scopes if set(s.servers) <= set(chunk.servers)
                                 and chunk.applicability.matches(s, today))
                    selected.setdefault(scope, []).append(chunk)
                # Assign each passage to its first eligible scope before sorting.
                # Preserve all scopes, including empty ones, and the default API order.
                order = dict.fromkeys((*selected, *scopes)) if rank_scopes else scopes
                return tuple(Retrieval(code, EvidenceLease(version, s, tuple(selected.get(s, ()))), mode)
                             for s in order)
            if not self.available:
                return response('unavailable')
            if approved_set_revision != version:
                return response('stale')
            if not self.allowed:
                return response('empty')
            allowed = {
                approval.key for doc, approval in self.allowed.values()
                if (document_ids is None or doc.id in document_ids)
                and any(doc.game == scope.game and set(scope.servers) <= set(doc.servers)
                        and doc.applicability.matches(scope, today) for scope in scopes)
            }
            rows = tuple(row for row in self.index if row.chunk.key in allowed)
            if not rows:
                return response('unavailable' if self.index_revision != version and allowed else 'missing')
            mode = self.index_mode
        queries = (query, focus_query) if focus_query is not None else (query,)
        vectors = (None,) * len(queries)
        if mode == 'hybrid':
            try:
                values = self.encoder.encode(queries, query=True)
                require(isinstance(values, (tuple, list)) and len(values) == len(queries), 'semantic_query_shape')
                vectors = tuple(checked_vector(value, self.encoder.dimensions) for value in values)
            except Exception:
                logger.warning('Knowledge retrieval using lexical fallback code=semantic_query_failed')
                mode = 'lexical'
        # Only the chat evidence path opts into compact, section-first results.
        # Focused readings and ordinary queries retain their full ranking.
        compact = prioritize_adjacent and focus_query is None and document_ids is None
        ranked = rank(query, rows, vectors[0], distinct_documents=compact)
        if focus_query is not None:
            focused = rank(focus_query, rows, vectors[1])
            # One participation passage precedes the main rules ranking;
            # both use the same filtered index, lease and final budget.
            ranked = tuple(dict.fromkeys((*focused[:1], *ranked)))
        chunks = bounded(complete_sections(ranked, rows), limit, max_chars,
                         prioritize_adjacent=prioritize_adjacent)
        if ranked and not chunks:
            return response('unavailable', mode=mode)
        results = response('ok' if chunks else 'missing', chunks, mode)
        if not self.validate_current(result.lease for result in results):
            return response('unavailable')
        return results

    def read_document(self, scope: KnowledgeScope, document_id: str, *,
                      section: str | None = None, offset: int = 0,
                      limit: int = 6, max_chars: int = 6000) -> DocumentRead:
        """Read ordered chunks of one approved, in-scope document without bypassing revocation or scope."""
        require(isinstance(scope, KnowledgeScope), 'knowledge_scope_missing')
        require(isinstance(document_id, str) and 0 < len(document_id.strip()) <= 200, 'knowledge_query_size')
        require(section is None or (isinstance(section, str) and len(section.strip()) <= 200), 'knowledge_query_size')
        require(type(offset) is int and offset >= 0, 'retrieval_budget')
        bounded((), limit, max_chars)
        doc_id = document_id.strip()
        self.observe()
        with self.lock:
            version = self.approved_set_revision
            today = datetime.fromtimestamp(self.clock(), timezone.utc).date().isoformat()
            empty = EvidenceLease(version, scope, ())
            if not self.available:
                return DocumentRead('unavailable', empty)
            pair = self.allowed.get(doc_id)
            if pair is None:
                return DocumentRead('missing', empty)
            doc, approval = pair
            if not (doc.game == scope.game and set(scope.servers) <= set(doc.servers)
                    and doc.applicability.matches(scope, today)):
                return DocumentRead('scope_mismatch', empty)
            all_chunks = tuple(split_document(doc, approval))
            section_map = {}
            chunk_meta = []
            for chunk in all_chunks:
                sec_tag, heading = _chunk_section(chunk)
                chunk_meta.append((chunk, sec_tag, heading))
                if sec_tag not in section_map:
                    section_map[sec_tag] = f'{sec_tag}: {heading}' if heading else sec_tag
            section_list = tuple(section_map.values())
            if section is not None and section.strip():
                sec_query = section.strip()
                idx_match = re.fullmatch(r's?(\d+)', sec_query, re.I) or re.match(r'^(s\d+)\s*:', sec_query, re.I)
                if idx_match:
                    raw_tag = idx_match[1].lower()
                    wanted_tag = raw_tag if raw_tag.startswith('s') else 's' + raw_tag
                    target_chunks = tuple(chunk for chunk, sec_tag, _ in chunk_meta if sec_tag == wanted_tag)
                    if not target_chunks:
                        needle = normalized(sec_query)
                        target_chunks = tuple(chunk for chunk, _, heading in chunk_meta if needle in normalized(heading))
                else:
                    needle = normalized(sec_query)
                    target_chunks = tuple(chunk for chunk, _, heading in chunk_meta if needle in normalized(heading))
                if not target_chunks:
                    return DocumentRead('missing', empty, total_chunks=len(all_chunks),
                                        offset=offset, has_more=False, sections=section_list)
            else:
                target_chunks = all_chunks
            sliced = target_chunks[offset:]
            if not sliced:
                return DocumentRead('missing', empty, total_chunks=len(target_chunks),
                                    offset=offset, has_more=False, sections=section_list)
            selected = bounded(sliced, limit, max_chars, prioritize_adjacent=True)
            if not selected:
                return DocumentRead('unavailable', empty, total_chunks=len(target_chunks),
                                    offset=offset, has_more=False, sections=section_list)
            lease = EvidenceLease(version, scope, selected)
        if not self.validate_current((lease,)):
            return DocumentRead('unavailable', EvidenceLease(version, scope, ()))
        return DocumentRead('ok', lease, mode=None, total_chunks=len(target_chunks),
                            offset=offset, has_more=(offset + len(selected)) < len(target_chunks),
                            sections=section_list)

    def valid(self, lease: EvidenceLease) -> bool:
        """Reobserve at each generation, send and context publication boundary."""
        return self.validate_current((lease,))

    def validate_current(self, leases) -> bool:
        """Validate one boundary against one current authority observation.

        Member reuse is local to this call. A revoked member invalidates the
        whole answer; callers still settle any model usage already incurred.
        """
        leases = tuple(leases)
        if not leases:
            return True
        if any(not isinstance(lease, EvidenceLease) for lease in leases):
            return False
        with self.lock:
            self.observe()
            if not self.available:
                return False
            today = datetime.fromtimestamp(self.clock(), timezone.utc).date().isoformat()
            referenced = {}
            for lease in leases:
                for chunk in lease.chunks:
                    pair = self.allowed.get(chunk.doc_id)
                    if pair is None:
                        return False
                    doc, approval = pair
                    if (chunk.key != approval.key or doc.game != lease.scope.game
                            or not set(lease.scope.servers) <= set(doc.servers)
                            or not doc.applicability.matches(lease.scope, today)):
                        return False
                    members = referenced.setdefault(chunk.doc_id, {})
                    if members.setdefault(chunk.chunk_id, chunk) != chunk:
                        return False
            for doc_id, members in referenced.items():
                # Keep only the requested members, never a second full document
                # or a cache of past approvals. Compare every evidence field.
                for canonical in split_document(*self.allowed[doc_id]):
                    expected = members.get(canonical.chunk_id)
                    if expected is not None:
                        if expected != canonical:
                            return False
                        del members[canonical.chunk_id]
                        if not members:
                            break
                if members:
                    return False
            return True

    @staticmethod
    def retention_proof(leases):
        # Persist identities and hashes, never another copy of reviewed prose.
        return [dict(scope=asdict(lease.scope),chunks=[dict(doc_id=c.doc_id,chunk_id=c.chunk_id,
                    digest=digest(canonical(asdict(c)))) for c in lease.chunks]) for lease in leases]

    def validate_retention(self,proof):
        with self.lock:
            self.observe()
            if not self.available:raise KnowledgeError('knowledge_retention_unavailable')
            leases=[]
            for item in proof:
                members=[]
                for expected in item['chunks']:
                    pair=self.allowed.get(expected['doc_id'])
                    if pair is None:return False
                    chunk=next((c for c in split_document(*pair) if c.chunk_id==expected['chunk_id']),None)
                    if chunk is None or digest(canonical(asdict(chunk)))!=expected['digest']:return False
                    members.append(chunk)
                leases.append(EvidenceLease('',KnowledgeScope(**item['scope']),tuple(members)))
            return self.validate_current(leases)

    def prepare_evidence(self, lease):
        if not lease.chunks or not self.valid(lease):
            raise KnowledgeError('knowledge_evidence_unavailable')
        text = evidence_json(lease.chunks)
        require(len(lease.chunks) <= 6 and len(text) <= 6000, 'retrieval_budget')
        return text

    def import_confirmed(self, staging: Path, delivery: dict, *, expected=None):
        """Full snapshot import; only call with user-supplied confirmed material.

        Owning the content directory excludes another live process. Live control
        integrations must call THIS instance, never a second CLI/SQLite owner.
        No approval or prose is generated by this operation.
        """
        from ..sources.knowledge_files import validate_delivery
        staging = staging.resolve()
        require(not staging.is_relative_to(self.root) and not self.root.is_relative_to(staging), 'knowledge_staging_overlap')
        scan = scan_directory(staging)
        validate_delivery(scan, delivery)
        with self.build_lock:
            self.observe()
            with self.lock:
                require(self.available, 'knowledge_state_unavailable')
                if expected is not None:
                    require(expected==[scan_directory(self.root).fingerprint,self.approved_set_revision],'knowledge_live_content_changed')
                self.transition(scan)
                baseline = scan_directory(self.root).fingerprint
                candidate = eligible(scan)
                require(all(a.approval_revision > self.authority['blocked'].get(d.id, 0)
                            for d, a in candidate.values()), 'approval_requires_new_confirmation')
                old = dict(self.allowed)
                authority = {**self.authority, 'blocked': dict(self.authority['blocked'])}
                for doc_id, (_, approval) in old.items():
                    replacement = candidate.get(doc_id)
                    if replacement is None or replacement[1].key != approval.key:
                        authority['blocked'][doc_id] = max(authority['blocked'].get(doc_id, 0), approval.approval_revision)
                try:
                    self.persist(authority)
                except sqlite3.Error:
                    self.available = False
                    raise KnowledgeError('knowledge_state_unavailable') from None
                self.publish_allowed({k: pair for k, pair in old.items()
                                      if pair[1].approval_revision > authority['blocked'].get(k, 0)})
                # Revocations/deletions above survive a failed candidate build.
                cached = {k: decode_json(v) for k, v in self.db.execute('SELECT key, value FROM vectors')}
            try:
                lexical = build_lexical_index(candidate.values())
                index, vectors, count = add_vectors(lexical, self.encoder, cached)
            except Exception as exc:
                self.index_error = str(exc) if isinstance(exc, KnowledgeError) else 'knowledge_index_build_failed'
                raise KnowledgeError(self.index_error) from None
            require(scan_directory(staging).fingerprint == scan.fingerprint, 'knowledge_staging_changed')
            with self.lock:
                current = scan_directory(self.root)
                # Refuse to overwrite external edits made during candidate work.
                require(current.fingerprint == baseline, 'knowledge_live_content_changed')
                try:
                    names = {name for name, _ in scan.files}
                    for name, text in scan.files:
                        atomic_text(safe_path(self.root, name), text)
                    for name, _ in current.files:
                        if name not in names:
                            safe_path(self.root, name).unlink()
                    atomic_text(safe_path(self.root, 'approvals.json'), scan.manifest_text)
                    self.observe()
                    require(self.available and {a.key for _, a in self.allowed.values()} == {a.key for _, a in candidate.values()},
                            'knowledge_import_not_observed')
                    with self.db:
                        self.db.execute('DELETE FROM vectors')
                        self.db.executemany('INSERT INTO vectors VALUES (?, ?)', [(k, canonical(v)) for k, v in vectors.items()])
                        self.db.execute('INSERT OR REPLACE INTO index_state VALUES (1, ?)', (self.approved_set_revision,))
                    self.index, self.index_revision = index, self.approved_set_revision
                    self.index_mode = 'hybrid'
                    self.last_build = {'at': self.clock(), 'encoded_chunks': count, 'chunks': len(index), 'revision': self.index_revision}
                    self.index_error = None
                except (OSError, sqlite3.Error, KnowledgeError):
                    self.observe()
                    raise
                return self.status()

    def withdraw_document(self,doc_id,reason,*,expected):
        """Durable deny floor precedes the existing-format revocation manifest."""
        from ..sources.knowledge_files import identifier, string
        identifier(doc_id);string(reason,'revocation_reason')
        with self.build_lock, self.lock:
            self.observe()
            scan=scan_directory(self.root)
            require(expected==[scan.fingerprint,self.approved_set_revision],'knowledge_live_content_changed')
            require(self.available and doc_id in self.allowed,'knowledge_document_not_approved')
            manifest=decode_json(scan.manifest_text)
            revision=manifest['revision']+1
            manifest['revision']=revision
            manifest['approved']=[row for row in manifest['approved'] if row['id']!=doc_id]
            manifest['revoked'].append(dict(id=doc_id,content_sha256=None,revocation_revision=revision,
                revoked_at=datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),reason=reason))
            blocked=dict(self.authority['blocked'])
            blocked[doc_id]=max(blocked.get(doc_id,0),revision)
            self.persist({**self.authority,'blocked':blocked})
            self.publish_allowed({key:pair for key,pair in self.allowed.items() if key!=doc_id})
            atomic_text(self.root/'approvals.json',canonical(manifest))
            self.observe()
            return self.status()


def atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.'+path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(text.replace('\r\n', '\n').replace('\r', '\n'))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def claim_file(path):
    handle = path.open('a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            if handle.tell() == 0:
                handle.write(b'0'); handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except BaseException:
        handle.close()
        raise
