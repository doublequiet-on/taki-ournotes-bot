"""Optional local accelerator for byte-identical knowledge snapshots."""

import ctypes
import logging
import os
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from .knowledge_files import KnowledgeError, KnowledgeScan, document_paths, read_text, require, safe_path

logger = logging.getLogger(__name__)


class Piece(ctypes.Structure):
    _fields_ = [('data', ctypes.c_char_p), ('length', ctypes.c_size_t)]


@dataclass(frozen=True)
class Snapshot:
    scan: KnowledgeScan
    names: tuple[str, ...]
    request: bytes
    contents: tuple[bytes, ...]
    pieces: ctypes.Array


class NativeKnowledgeScan:
    def __init__(self, root: Path, library: Path):
        self.root = root
        self.root_bytes = str(root).encode('utf-8')
        self.match = ctypes.CDLL(str(library)).taki_knowledge_same_v1
        self.match.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t,
            ctypes.POINTER(Piece), ctypes.c_size_t, ctypes.c_size_t,
        ]
        self.match.restype = ctypes.c_bool
        self.snapshot: Snapshot | None = None

    @classmethod
    def configured(cls, root):
        setting = os.getenv('OURNOTES_KNOWLEDGE_NATIVE_LIBRARY', '').strip()
        if not setting:
            return None
        library = Path(setting)
        try:
            if not library.is_absolute():
                raise ValueError('an absolute library path is required')
            return cls(root, library)
        except (OSError, AttributeError, ValueError) as exc:
            logger.warning('Knowledge native scanner unavailable: %s', exc)
            return None

    def observe(self, scan_directory):
        saved = self.snapshot
        self.snapshot = None
        if saved is not None and self.matches(saved):
            self.snapshot = saved
            return saved.scan
        scan = scan_directory(self.root)
        if scan.documents and not scan.issues:
            names = tuple(doc.file for doc in scan.documents)
            files = dict(scan.files)
            contents = tuple(files[name].encode('utf-8') for name in names)
            request = '\0'.join(names).encode('utf-8')
            pieces = (Piece * len(contents))(*(Piece(data, len(data)) for data in contents))
            self.snapshot = Snapshot(scan, names, request, contents, pieces)
        return scan

    def matches(self, saved):
        path = safe_path(self.root, 'approvals.json')
        try:
            initial = read_text(path)
        except FileNotFoundError:
            return False
        if initial != saved.scan.manifest_text:
            return False
        try:
            if any(actual != expected for actual, expected in zip_longest(document_paths(self.root), saved.names)):
                return False
        except (OSError, KnowledgeError):
            return False
        if not self.match(self.root_bytes, len(self.root_bytes), saved.request, len(saved.request),
                          saved.pieces, len(saved.pieces), 2):
            return False
        try:
            current = read_text(path)
        except FileNotFoundError:
            current = None
        require(current == initial, 'approval_changed_during_scan')
        return True
