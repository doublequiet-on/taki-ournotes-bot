"""Collect public Arena standings from Haneoka independently of user queries and event sampling."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from threading import Event, Lock
import time

from ..domain.public_queries import PublicQueryError
from ..domain.query_cancellation import thread_cancel_event
from ..domain.query_policy import public_query_access
from ..query.arena_history import read_arena_page
from ..query.ranking_positions import ARENA_POSITIONS
from ..sources.arena_store import PAUSE_BYTES, WARN_BYTES, arena_free_bytes, record_arena_sample
from ..sources.haneoka.public_queries import PublicQueries
from ..sources.haneoka.transport import public_http_scope


# The first page also supplies T2, T3 and player matches for races. Keep whole
# pages, even when the upstream already archives some ranks on that page.
_OVERVIEW = tuple(sorted({(p - 1) // 100 * 100 + 1 for p in ARENA_POSITIONS}))
_OTHER = tuple(first for first in range(1, 1001, 100) if first not in _OVERVIEW)
_ROUNDS = 3
_CYCLE = tuple(first for phase in range(_ROUNDS) for first in (*_OVERVIEW, *_OTHER[phase::_ROUNDS]))
logger = logging.getLogger(__name__)


class ArenaSampler:
    def __init__(self, path, instance, app, servers, interval, *, clock=time.time):
        self.path, self.instance, self.app = path, instance, app
        self.servers, self.interval = servers, interval
        self.clock = clock
        # PublicQueries holds its lock during HTTP. Keep slow regions and foreground queries independent.
        self.sources = {region: PublicQueries(clock=clock) for region in servers}
        self.cursor = {}
        self.retry_at = 0
        self.write_lock = Lock()

    def sample_arena(self):
        free = arena_free_bytes(self.path)
        if free < PAUSE_BYTES:
            logger.warning("Arena sampling paused: free_bytes=%d below 4 GiB", free)
            return {"code": "low_disk", "pages": {}, "interval_seconds": self.interval,
                    "regions": {}, "free_bytes": free, "disk_warning": True}
        if free < WARN_BYTES:
            logger.warning("Arena sampling disk warning: free_bytes=%d below 5 GiB", free)
        stop = thread_cancel_event.get() or Event()
        # PublicQueries allows 25s per HTTP call. Avoid starting a page too late to finish the round.
        deadline = time.monotonic() + self.interval - 25
        with ThreadPoolExecutor(max_workers=len(self.servers), thread_name_prefix="arena") as pool:
            jobs = {region: pool.submit(self._region, region, stop, deadline) for region in self.servers}
            regions = {region: dict(job.result()) for region, job in jobs.items()}
        counts = sum((Counter(values) for values in regions.values()), Counter())
        failures = set(counts) - {"stored", "duplicate", "inactive", "empty"}
        if failures:
            logger.warning("Arena sampling incomplete counts=%s", regions)
        code = "partial" if failures else "fresh" if counts["stored"] else "cached" if counts["duplicate"] else "empty"
        ending_free = arena_free_bytes(self.path)
        if counts["low_disk"] or ending_free < PAUSE_BYTES:
            code = "low_disk"
        if ending_free < WARN_BYTES <= free:
            logger.warning("Arena sampling disk warning: free_bytes=%d below 5 GiB", ending_free)
        free = ending_free
        return {"code": code, "pages": dict(counts), "interval_seconds": self.interval, "regions": regions,
                "free_bytes": free, "disk_warning": free < WARN_BYTES or code == "low_disk"}

    def _region(self, region, stop, deadline):
        counts = Counter()
        if self.clock() < self.retry_at:
            return {"rate_limit_wait": 1}
        with public_query_access(), public_http_scope():
            try:
                self._collect(region, counts, stop, deadline)
            except PublicQueryError as exc:
                counts[exc.status] += 1
                if exc.status == "rate_limited":
                    with self.write_lock:
                        self.retry_at = max(self.retry_at, self.clock() + (exc.retry_after or self.interval))
                # Shared storage errors and rate limits apply to all four workers.
                if exc.status in {"rate_limited", "low_disk", "storage_error"}:
                    stop.set()
        return counts

    def _collect(self, region, counts, stop, deadline):
        source = self.sources[region]
        if stop.is_set():
            counts["stopped"] += 1
            return
        catalog = json.loads(source.arena(region).body)
        now = int(self.clock() * 1000)
        active = [s for s in catalog["entries"].values() if s["startAt"] <= now <= s["endAt"]]
        if len(active) != 1:
            counts["invalid_source" if active else "inactive"] += 1
            return
        season = active[0]
        bands = tuple(sorted({league["bandId"] for league in season["leagues"]}))
        if not bands:
            counts["empty"] += 1
            return

        # A single cursor across all three rounds resumes at the first untried
        # window, even when a slow region repeatedly exhausts its time budget.
        windows = [(band, first) for first in _CYCLE for band in bands]
        budget = len(windows) // _ROUNDS
        spacing = (self.interval - 25) * .75 / budget
        next_page = time.monotonic() + spacing * self.servers.index(region) / len(self.servers)
        scope = season["seasonId"], bands
        previous, index = self.cursor.get(region, (None, 0))
        if previous != scope:
            index = 0
        for _ in range(budget):
            if stop.wait(max(0, min(next_page, deadline) - time.monotonic())):
                counts["stopped"] += 1
                return
            if time.monotonic() >= deadline:
                counts["overrun"] += 1
                return
            if int(self.clock() * 1000) > season["endAt"]:
                counts["inactive"] += 1
                return
            next_page = time.monotonic() + spacing
            band, first = windows[index]
            index = (index + 1) % len(windows)
            self.cursor[region] = scope, index
            try:
                observation = read_arena_page(source, region, band, season, first)
            except PublicQueryError as exc:
                if exc.status == "rate_limited":
                    raise
                counts[exc.status] += 1
                continue
            page = observation.page
            if page is None:
                counts[observation.issue] += 1
                continue
            # A trusted but empty window is a break in every position's series.
            # SQLite has one writer. Do not hold this lock over a source request or throttle wait.
            with self.write_lock:
                if stop.is_set():
                    counts["stopped"] += 1
                    return
                state = record_arena_sample(self.path, self.instance, self.app, region, band, page,
                                            int(self.clock() * 1000))
            counts["empty" if not page.slots and state == "stored" else state] += 1
