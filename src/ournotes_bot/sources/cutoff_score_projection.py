# L3
# Input: Historical score JSON rows and the original request's rank order.
# Output: Score tuples including nulls, or None when Python must decode the batch.
# Pos: Sources / cutoff_history optional read-side projection; see L2-2.md.
# Effects: Loads only an explicitly configured local shared library.
"""Optional native projection of the historical score array format."""

import ctypes
import logging
import os
from functools import lru_cache
from pathlib import Path

MAX_BATCH_ROWS = 512
MAX_BATCH_BYTES = 2_000_000


@lru_cache(maxsize=2)
def _load(path: str):
    try:
        if not Path(path).is_absolute():
            raise ValueError("an absolute library path is required")
        project = ctypes.CDLL(path).taki_cutoff_project_v1
        project.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_size_t, ctypes.POINTER(ctypes.c_int64),
        ]
        project.restype = ctypes.c_bool
        return project
    except (OSError, AttributeError, ValueError) as exc:
        logging.getLogger(__name__).warning("Cutoff native score projector unavailable: %s", exc)
        return None


def score_projector(ranks):
    path = os.getenv("OURNOTES_CUTOFF_NATIVE_LIBRARY", "").strip()
    if not path or not isinstance(ranks, (tuple, list)) or not 1 <= len(ranks) <= 32:
        return None
    if any(type(rank) is not int or not 1 <= rank < 2**32 for rank in ranks):
        return None
    project = _load(path)
    if project is None:
        return None
    width = len(ranks)
    positions = (ctypes.c_uint32 * width)(*ranks)

    def decode(rows):
        if not all(isinstance(row, str) for row in rows):
            return None
        if sum(map(len, rows)) + len(rows) - 1 > MAX_BATCH_BYTES:
            return None
        try:
            raw = b"\0".join(row.encode("ascii") for row in rows)
        except UnicodeEncodeError:
            return None
        destination = (ctypes.c_int64 * (width * len(rows)))()
        if not project(raw, len(raw), len(rows), positions, width, destination):
            return None
        return [tuple(None if score == -1 else score for score in destination[start:start + width])
                for start in range(0, len(destination), width)]

    return decode
