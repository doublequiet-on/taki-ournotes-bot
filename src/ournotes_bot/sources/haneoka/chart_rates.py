# L3: Validate public Haneoka v12 chart rates and packed judgment timelines.
# Effects: Bounded in-memory decompression only. No network, credentials or disk cache.
from __future__ import annotations

import base64
import math
import zlib

from ...domain.meta_query import LiveRates
from ..json_validation import decode_json


def _timeline_index(table):
    if not isinstance(table, dict) or table.get('format') != 'gzip-delta-v1':
        return {}
    types, index, data = (table.get(k) for k in ('noteTypes', 'index', 'data'))
    if not (isinstance(types, list) and 0 < len(types) <= 256 and isinstance(index, list)
            and all(isinstance(t, list) and len(t) == 2 and all(type(v) is int for v in t) for t in types)
            and isinstance(data, str) and len(index) <= 20_000):
        return {}
    limit = 8_000_000
    try:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = inflater.decompress(base64.b64decode(data, validate=True), limit + 1)
    except (ValueError, zlib.error):
        return {}
    if len(raw) > limit or not inflater.eof or inflater.unused_data:
        return {}
    entries, offset = {}, 0
    for entry in index:
        if not isinstance(entry, list) or len(entry) != 3:
            return {}
        key, length, _ = entry
        if (not isinstance(key, str) or key in entries or type(length) is not int
                or length < 0 or offset + length > len(raw)):
            return {}
        entries[key] = (memoryview(raw)[offset:offset + length], len(types))
        offset += length
    return entries if offset == len(raw) else {}


def _peak(timeline, count):
    if not timeline:
        return None
    data, types = timeline
    offset = 0

    def integer():
        nonlocal offset
        marker = data[offset]
        offset += 1
        if marker < 255:
            return marker
        value = 255
        for shift in range(0, 35, 7):
            byte = data[offset]
            offset += 1
            value += (byte & 127) << shift
            if byte < 128:
                return value
        raise ValueError('oversized delta')

    times = []
    left = stamp = 0
    best = (0, 0)
    try:
        for _ in range(count):
            stamp += integer()
            if stamp > 2_147_483_647 or integer() >= types:
                return None
            times.append(stamp)
            while stamp - times[left] >= 2000:
                left += 1
            if len(times) - left > best[1]:
                best = (times[left], len(times) - left)
    except (IndexError, ValueError):
        return None
    return best if offset == len(data) else None


def _rate(value):
    return type(value) in (int, float) and 0 <= value <= 1_000 and math.isfinite(value)


def _ss(rows, index):
    if not isinstance(rows, list):
        return None
    targets = [row[index] for row in rows if isinstance(row, list) and len(row) == 3 and row[0] == 7]
    if len(targets) == 1 and type(targets[0]) is int and 0 < targets[0] <= 2_147_483_647:
        return targets[0]


def decode_rates(raw, snapshot):
    """The public static file has no release headers. Bind both IDs and each chart's count."""
    table = decode_json(raw)
    if (not isinstance(table, dict) or table.get('schema') != 'haneoka-chart-rates-v12'
            or table.get('releaseId') != snapshot.source.release_id
            or table.get('sourceId') != snapshot.source.source_id
            or not isinstance(table.get('charts'), dict)):
        raise ValueError('chart rate version or shape mismatch')
    timelines = _timeline_index(table.get('scoreTimelines'))
    great = table.get('greatFactor')
    great = great if _rate(great) and great <= 1 else None
    results = {}
    for song in snapshot.songs:
        for i, chart in enumerate(song.charts):
            values = dict(chart)
            count = values.get('notes')
            if 'play_level' not in values or not count:
                continue
            key = f'{song.song_id}:{i}'
            row = table['charts'].get(key)
            if not isinstance(row, dict) or type(row.get('notes')) is not int or row['notes'] != count:
                continue
            base, windows, ranks = (row.get(k) for k in ('base', 'windows', 'ranks'))
            if not (isinstance(windows, list) and len(windows) == 25 and all(
                    isinstance(w, list) and len(w) == 5 and all(_rate(v) for v in w) for w in windows)):
                windows = []
            battle = _ss(ranks, 2)
            results[key] = LiveRates(count, base if _rate(base) and base else None, tuple(map(tuple, windows)),
                                     great, _ss(ranks, 1), 5 * battle if battle and battle <= 2_147_483_647 // 5 else None,
                                     _peak(timelines.get(key), count))
    return results
