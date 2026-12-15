# L3: Single-process SQLite delivery facts; no bodies, SDK objects or image blobs.
# Effects: Exclusive file ownership, bounded retained metadata, atomic intent/ACK writes.
from __future__ import annotations
import os
import sqlite3
import time
from pathlib import Path
from .backend_protocol import ProtocolError, require


class Ledger:
    def __init__(self, path, namespace, runtime, now, capacity=4096, retention=86400, *,
                 request_capacity=None, context_capacity=None, epoch_capacity=None):
        # Keep the positional capacity API for older local callers; production passes
        # each limit explicitly so increasing requests never widens the other gates.
        limits = {'request': capacity if request_capacity is None else request_capacity,
                  'context': capacity if context_capacity is None else context_capacity,
                  'epoch': capacity if epoch_capacity is None else epoch_capacity}
        for name, value in limits.items():
            require(type(value) is int and 0 < value <= 2**63-1,
                    'ledger_'+name+'_capacity_configuration')
        self.request_capacity = limits['request']
        self.context_capacity = limits['context']
        self.epoch_capacity = limits['epoch']
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = self.path.with_suffix('.lock').open('a+b')
        self.lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                if not self.lock.read(1):
                    self.lock.write(b'0'); self.lock.flush()
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise ProtocolError('backend_already_running', 409) from None
        self.capacity, self.retention = self.request_capacity, retention
        self.db = None
        try:
            self.db = sqlite3.connect(self.path)
            self.db.row_factory = sqlite3.Row
            self.db.executescript('''
                PRAGMA foreign_keys=ON;
                PRAGMA synchronous=FULL;
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS epochs(epoch TEXT PRIMARY KEY, active INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS highwater(context TEXT PRIMARY KEY, seq INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS personal_regions(
                    context TEXT PRIMARY KEY, region TEXT NOT NULL CHECK(region IN ('jp','tw','kr','en')));
                CREATE TABLE IF NOT EXISTS requests(
                    id TEXT PRIMARY KEY, digest TEXT NOT NULL, epoch TEXT NOT NULL, runtime TEXT NOT NULL,
                    status TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
                    delivery TEXT NOT NULL UNIQUE, context TEXT NOT NULL, ingress INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS parts(
                    delivery TEXT NOT NULL REFERENCES requests(delivery) ON DELETE CASCADE,
                    id TEXT NOT NULL, position INTEGER NOT NULL, mode TEXT NOT NULL,
                    status TEXT NOT NULL, attempt TEXT, message TEXT, receipt TEXT,
                    PRIMARY KEY(delivery,id));
                CREATE TABLE IF NOT EXISTS projections(
                    delivery TEXT NOT NULL, part TEXT NOT NULL, digest TEXT NOT NULL,
                    expires REAL NOT NULL, state TEXT NOT NULL, acknowledged REAL,
                    PRIMARY KEY(delivery,part),
                    FOREIGN KEY(delivery,part) REFERENCES parts(delivery,id) ON DELETE CASCADE);
            ''')
            with self.db:
                schema = self.db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
                require(schema is None or schema[0] in ('1','2'), 'ledger_schema', 409)
                self.db.execute("INSERT OR REPLACE INTO meta VALUES('schema','2')")
                row = self.db.execute("SELECT value FROM meta WHERE key='namespace'").fetchone()
                require(row is None or row[0] == namespace, 'ledger_namespace', 409)
                self.db.execute("INSERT OR IGNORE INTO meta VALUES('namespace',?)", (namespace,))
                self.db.execute("UPDATE requests SET status='expired' WHERE status IN ('preparing','prepared')")
                self.db.execute("UPDATE parts SET status='uncertain' WHERE status='sending'")
                self.db.execute("UPDATE parts SET status='expired' WHERE status='pending'")
                self.db.execute('UPDATE epochs SET active=0')
                self.db.execute('DELETE FROM highwater')
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.db is not None: self.db.close()
        self.lock.close()

    def request(self, request_id):
        row = self.db.execute('SELECT * FROM requests WHERE id=?', (request_id,)).fetchone()
        return dict(row) if row else None

    def by_delivery(self, delivery):
        row = self.db.execute('SELECT * FROM requests WHERE delivery=?', (delivery,)).fetchone()
        return dict(row) if row else None

    def parts(self, delivery):
        return [dict(row) for row in self.db.execute('SELECT * FROM parts WHERE delivery=? ORDER BY position', (delivery,))]

    def sent_message(self, message_id):
        return self.db.execute("SELECT 1 FROM parts WHERE message=? AND receipt='success' LIMIT 1",
                               (message_id,)).fetchone() is not None

    def admin_rows(self):
        """Bounded read of retained facts, without expiry or lifecycle transitions."""
        return [dict(row) for row in self.db.execute(
            'SELECT id,delivery,created,status,runtime FROM requests ORDER BY created DESC,id DESC LIMIT ?', (self.request_capacity,))]

    def capacity_status(self):
        """Read actual retained counts, including records above a lowered limit."""
        row = self.db.execute("""SELECT
            (SELECT count(*) FROM requests) AS requests,
            (SELECT count(*) FROM highwater) AS highwater,
            (SELECT count(*) FROM epochs) AS epochs,
            (SELECT count(*) FROM requests WHERE EXISTS
                (SELECT 1 FROM parts WHERE parts.delivery=requests.delivery
                 AND parts.status IN ('sending','uncertain'))) AS unresolved_requests,
            (SELECT count(*) FROM parts WHERE status IN ('sending','uncertain')) AS unresolved_parts
        """).fetchone()
        limits = {'requests': self.request_capacity, 'highwater': self.context_capacity,
                  'epochs': self.epoch_capacity}
        reasons = {'requests': 'ledger_capacity', 'highwater': 'context_capacity', 'epochs': 'epoch_capacity'}
        return {'counts': dict(row), 'limits': limits, 'retention_seconds': self.retention,
                'at_capacity': {name: row[name] >= limit for name, limit in limits.items()},
                'reason_codes': {name: reasons[name] for name, limit in limits.items() if row[name] >= limit}}

    def admin_parts(self):
        grouped = {}
        for row in self.db.execute('SELECT delivery,id,position,mode,status,receipt FROM parts ORDER BY delivery,position'):
            grouped.setdefault(row['delivery'], []).append(dict(row))
        return grouped

    def active(self, epoch):
        row = self.db.execute('SELECT active FROM epochs WHERE epoch=?', (epoch,)).fetchone()
        return bool(row and row[0])

    def register(self, epoch):
        row = self.db.execute('SELECT active FROM epochs WHERE epoch=?', (epoch,)).fetchone()
        if row:
            require(row[0], 'retired_epoch', 409)
            return False
        require(self.db.execute('SELECT count(*) FROM epochs').fetchone()[0] < self.epoch_capacity, 'epoch_capacity', 503)
        with self.db:
            self.db.execute('UPDATE epochs SET active=0')
            self.db.execute('INSERT INTO epochs VALUES(?,1)', (epoch,))
            self.db.execute('DELETE FROM highwater')
        return True

    def retire(self, epoch):
        with self.db:
            self.db.execute('UPDATE epochs SET active=0 WHERE epoch=?', (epoch,))

    def personal_region(self, context_id):
        row = self.db.execute('SELECT region FROM personal_regions WHERE context=?', (context_id,)).fetchone()
        return row[0] if row else None

    def admit(self, request, runtime, delivery, now, *, region_change=None):
        require(self.active(request.gateway_epoch), 'inactive_epoch', 409)
        row = self.db.execute('SELECT seq FROM highwater WHERE context=?', (request.context_id,)).fetchone()
        require(row is None or request.ingress_seq > row[0], 'stale_admission', 409)
        with self.db:
            # Unresolved attempts are never forgotten by routine retention cleanup.
            self.db.execute("DELETE FROM requests WHERE created<? AND status NOT IN ('preparing','prepared') "
                            "AND NOT EXISTS (SELECT 1 FROM parts WHERE parts.delivery=requests.delivery "
                            "AND parts.status IN ('sending','uncertain')) AND NOT EXISTS "
                            "(SELECT 1 FROM projections p WHERE p.delivery=requests.delivery AND p.state='pending' AND p.expires>?)", (now-self.retention,now))
            require(self.db.execute('SELECT count(*) FROM requests').fetchone()[0] < self.request_capacity, 'ledger_capacity', 503)
            require(row is not None or self.db.execute('SELECT count(*) FROM highwater').fetchone()[0] < self.context_capacity,
                    'context_capacity', 503)
            self.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (request.request_id, request.content_digest, request.gateway_epoch, runtime, 'preparing',
                             now, request.timestamp_ms/1000+298, delivery, request.context_id, request.ingress_seq))
            self.db.execute('INSERT OR REPLACE INTO highwater VALUES(?,?)', (request.context_id, request.ingress_seq))
            if region_change == '':
                self.db.execute('DELETE FROM personal_regions WHERE context=?', (request.context_id,))
            elif region_change is not None:
                self.db.execute('INSERT OR REPLACE INTO personal_regions VALUES(?,?)', (request.context_id, region_change))

    def processing_hint(self, delivery):
        with self.db:
            self.db.execute("INSERT INTO parts VALUES(?, '0', 0, 'primary', 'pending', NULL, NULL, NULL)",(delivery,))

    def prepared(self, delivery, count, *, start=0, projections=()):
        with self.db:
            self.db.executemany("INSERT INTO parts VALUES(?,?,?,'primary','pending',NULL,NULL,NULL)",
                                ((delivery, str(i), i) for i in range(start,count)))
            self.db.execute("UPDATE requests SET status='prepared' WHERE delivery=?", (delivery,))
            self.db.executemany("INSERT INTO projections VALUES(?,?,?,?,'candidate',NULL)",
                                [(delivery,part,digest,expires) for part,digest,expires in projections])

    def finish(self, delivery, status, *, allow_late_context=True):
        with self.db:
            self.db.execute('UPDATE requests SET status=? WHERE delivery=?', (status, delivery))
            self.db.execute("UPDATE parts SET status='expired' WHERE delivery=? AND status='pending'", (delivery,))
            self.db.execute("UPDATE parts SET status='uncertain' WHERE delivery=? AND status='sending'", (delivery,))
            if not allow_late_context:
                self.db.execute("UPDATE projections SET state='blocked' WHERE delivery=? AND state='candidate'", (delivery,))

    def has_unknown(self, delivery):
        """A grant without a receipt is unknown; a definite rejection is not."""
        return self.db.execute("SELECT 1 FROM parts WHERE delivery=? AND status IN ('sending','uncertain') LIMIT 1",
                               (delivery,)).fetchone() is not None

    def fallback(self, delivery, part_id):
        with self.db:
            self.db.execute("UPDATE parts SET mode='fallback',id=? WHERE delivery=? AND id=?", (part_id+':f', delivery, part_id))

    def intent(self, delivery, part_id, attempt):
        row = next((p for p in self.parts(delivery) if p['id'] == part_id), None)
        require(row is not None, 'unknown_part', 404)
        if row['attempt']:
            require(row['attempt'] == attempt, 'attempt_conflict', 409)
            return 'existing'
        require(row['status'] == 'pending', 'part_not_pending', 409)
        with self.db:
            self.db.execute("UPDATE parts SET status='sending',attempt=? WHERE delivery=? AND id=?", (attempt, delivery, part_id))
        return 'granted'

    def ack(self, delivery, part_id, attempt, status, message, *, allow_context=True, now=None):
        row = next((p for p in self.parts(delivery) if p['id'] == part_id), None)
        require(row is not None and row['attempt'] == attempt, 'attempt_mismatch', 409)
        duplicate = row['receipt'] is not None
        if duplicate:
            require(row['receipt'] == status and row['message'] == message, 'receipt_conflict', 409)
        else:
            require(row['status'] in ('sending', 'uncertain'), 'receipt_transition', 409)
        with self.db:
            if not allow_context:
                self.db.execute("UPDATE projections SET state='blocked' WHERE delivery=? AND state IN ('candidate','pending')",
                                (delivery,))
            if duplicate: return False
            self.db.execute('UPDATE parts SET status=?,receipt=?,message=? WHERE delivery=? AND id=?',
                            (status, status, message, delivery, part_id))
            self.db.execute("UPDATE projections SET state=CASE WHEN state='blocked' THEN state ELSE ? END,"
                            'acknowledged=? WHERE delivery=? AND part=?',
                ('pending' if status=='success' and allow_context else 'blocked',time.time() if now is None else now,delivery,part_id))
        return True

    def projection_rows(self,delivery=None):
        return [dict(row) for row in self.db.execute('''SELECT p.*,s.receipt,s.message,s.attempt
            FROM projections p JOIN parts s ON s.delivery=p.delivery AND s.id=p.part
            WHERE (? IS NULL OR p.delivery=?)''',(delivery,delivery))]

    def projection_done(self,delivery,part,state):
        require(state in ('done','blocked','expired','gap'),'projection_state')
        with self.db:self.db.execute('UPDATE projections SET state=? WHERE delivery=? AND part=?',(state,delivery,part))
