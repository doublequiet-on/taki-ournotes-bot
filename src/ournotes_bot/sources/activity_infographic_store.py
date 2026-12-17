# L3: Persist the observed activity per game region and atomically replace complete PNG/JPEG images keyed by schedule.
from contextlib import closing
from dataclasses import asdict, dataclass
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
import time

from ..domain.query_images import MAX_IMAGE_BYTES
from ..domain.regions import REGIONS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ActivityPeriod:
    event_id: str
    title: str
    start: int
    end: int
    server: str = "jp"

    def __post_init__(self):
        if (self.server not in REGIONS or not isinstance(self.event_id, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', self.event_id)
                or not isinstance(self.title, str) or not 0 < len(self.title) <= 300
                or type(self.start) is not int or type(self.end) is not int
                or not 0 < self.start < self.end < 10**14):
            raise ValueError('invalid activity period')

    @property
    def image_name(self):
        return self.filename()

    def filename(self, *, preview=False):
        suffix = '-preview.jpg' if preview else '.jpg'
        return f'{self.server}-{self.event_id}-{self.start}-{self.end}{suffix}'

    def active(self, now):
        return self.start / 1000 <= now <= self.end / 1000


def write_atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=path.name+'.', suffix='.tmp', delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content)
            file.close()
            temporary.replace(path)
        finally:
            file.close()
            temporary.unlink(missing_ok=True)


def _valid_image(name, start, end):
    if name.endswith('.png'):
        return start == b'\x89PNG\r\n\x1a\n' and end == b'IEND\xaeB\x60\x82'
    return start.startswith(b'\xff\xd8') and end.endswith(b'\xff\xd9')


class ActivityInfographicStore:
    image_limit = MAX_IMAGE_BYTES

    def __init__(self, directory, server="jp"):
        self.directory = Path(directory)
        self.region = REGIONS[server]
        self.manifest = self.directory / ('current.v1.json' if server == 'jp' else f'current.{server}.v1.json')
        self.layout = self.directory / f'layout.{server}.v2'

    def period(self):
        try:
            with self.manifest.open('rb') as source:
                data = source.read(4097)
            if len(data) > 4096:
                raise ValueError('oversize activity manifest')
            period = ActivityPeriod(**json.loads(data))
            self._check_region(period)
            return period
        except FileNotFoundError:
            return None

    def _check_region(self, period):
        if period.server != self.region.code:
            raise ValueError('foreign activity period')

    def observe(self, period):
        self._check_region(period)
        record = asdict(period)
        if period.server == 'jp':
            del record['server']  # Keep the original JP manifest readable on rollback.
        write_atomic(self.manifest, json.dumps(record, ensure_ascii=False).encode())

    def _image_name(self, period, *, preview=False):
        self._check_region(period)
        jpg = period.filename(preview=preview)
        png = jpg.removesuffix('.jpg') + '.png'
        return png if (self.directory / png).is_file() else jpg

    def image(self, period):
        return self._read_image(self._image_name(period)) or self._read_image(self._image_name(period, preview=True))

    def _read_image(self, name):
        try:
            path = self.directory / name
            if path.is_symlink():
                return None
            with path.open('rb') as source:
                data = source.read(self.image_limit + 1)
        except FileNotFoundError:
            return None
        if 4 <= len(data) <= self.image_limit and _valid_image(name, data[:8], data[-8:]):
            return data
        return None

    def ready(self, period, *, preview=False):
        try:
            path = self.directory / self._image_name(period, preview=preview)
            if path.is_symlink():
                return False
            with path.open('rb') as source:
                size = source.seek(0, 2)
                if not 4 <= size <= self.image_limit:
                    return False
                source.seek(0)
                start = source.read(8)
                source.seek(max(0, size - 8))
                return _valid_image(path.name, start, source.read(8))
        except FileNotFoundError:
            return False

    def current_layout(self, period):
        """Keep curated PNGs. Older generated JPEGs remain readable during replacement."""
        self._check_region(period)
        if self._image_name(period).endswith('.png'):
            return True
        try:
            with self.layout.open('rb') as source:
                return source.read(128) == period.image_name.encode()
        except FileNotFoundError:
            return False

    def publish(self, period, image, *, preview=False):
        self._check_region(period)
        jpg = period.filename(preview=preview)
        png = jpg.removesuffix('.jpg') + '.png'
        name = png if image.startswith(b'\x89PNG') else jpg
        if not 4 <= len(image) <= self.image_limit or not _valid_image(name, image[:8], image[-8:]):
            raise ValueError('invalid activity image')
        write_atomic(self.directory / name, image)
        if name != png:
            (self.directory / png).unlink(missing_ok=True)
            if not preview:
                write_atomic(self.layout, period.image_name.encode())

    def lookup(self, *, now=None):
        text, image, status, _ = self.lookup_with_name(now=now)
        return text, image, status

    def lookup_with_name(self, *, now=None):
        period = self.period()
        if period is None:
            return f'{self.region.label}本期一图流准备中。', None, 'pending', None
        now = time.time() if now is None else now
        name = self._image_name(period)
        image = self._read_image(name)
        if image is None:
            name = self._image_name(period, preview=True)
            image = self._read_image(name)
        if image is None:
            return (f'{self.region.label}本期一图流准备中。' if period.active(now) else f'{self.region.label}暂无可用的活动一图流。'), None, 'pending', None
        status = '尚未开始' if now < period.start / 1000 else '进行中' if period.active(now) else '已结束'
        return f'{self.region.label} · 《{period.title}》 · {status}', image, 'success', name

    @property
    def receipts_path(self):
        return self.directory / 'group-image-receipts.v1.sqlite3'

    def remember_delivery(self, scope, digest, name, data):
        # Only called for an acknowledged infographic. Replace refreshes its rowid
        # so the bounded index retains the most recently delivered group/image pairs.
        try:
            with closing(sqlite3.connect(self.receipts_path, timeout=0)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS receipts(
                    scope TEXT, digest TEXT, name TEXT, sha256 TEXT, PRIMARY KEY(scope,digest))""")
                db.execute('INSERT OR REPLACE INTO receipts VALUES(?,?,?,?)',
                           (hashlib.sha256(scope.encode()).hexdigest(), digest, name, hashlib.sha256(data).hexdigest()))
                db.execute('DELETE FROM receipts WHERE rowid IN (SELECT rowid FROM receipts ORDER BY rowid DESC LIMIT -1 OFFSET 256)')
        except (OSError, sqlite3.Error) as exc:
            logger.warning('Infographic delivery index write failed: %s', type(exc).__name__)

    def delivered_image(self, scope, digest):
        try:
            if not self.receipts_path.is_file():
                return None
            with closing(sqlite3.connect(self.receipts_path.absolute().as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
                row = db.execute('SELECT name, sha256 FROM receipts WHERE scope=? AND digest=?',
                                 (hashlib.sha256(scope.encode()).hexdigest(), digest)).fetchone()
            if not row or not isinstance(row[0], str) or not re.fullmatch(r'(?:jp|tw|kr|en)-[1-9][0-9]{0,18}-[0-9]{1,14}-[0-9]{1,14}(?:-preview)?\.(?:jpg|png)', row[0]):
                return None
            data = self._read_image(row[0])
            if data and hashlib.sha256(data).hexdigest() == row[1]:
                return data
        except (OSError, sqlite3.Error) as exc:
            logger.warning('Infographic delivery index read failed: %s', type(exc).__name__)
        return None
