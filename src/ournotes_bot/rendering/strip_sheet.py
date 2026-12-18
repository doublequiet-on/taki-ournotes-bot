"""In-memory, lossless row storage for large browser captures.

Pillow still decodes and joins every tile. Store each complete row of tiles
as independent RGB blocks so retries need neither the socket nor a full canvas.
"""
from __future__ import annotations

from ctypes import c_float
import io
import logging
import math
import os
from functools import lru_cache

from PIL import Image

from ..domain.query_images import MAX_IMAGE_BYTES, PRIVATE_IMAGE_BYTES

logger = logging.getLogger(__name__)
JPEG_ONLY_PIXELS = 32_000_000
_MAX_ROW_PIXELS = 8_000_000
_MAX_PACKED = 96 * 1024 * 1024


def _matches_pillow(codec):
    # The system library can change independently of Pillow after deployment.
    # Probe both sampling modes with odd dimensions and strongly varying chroma.
    pixels = bytes((i * 83) % 256 for i in range(17 * 15 * 3))
    blocks = ((15, codec.pack(pixels)),)
    with Image.frombytes("RGB", (17, 15), pixels) as image:
        for quality, sub in ((95, 0), (72, 2)):
            with io.BytesIO() as output:
                image.save(output, "JPEG", quality=quality, subsampling=sub, optimize=False)
                if codec.jpeg(blocks, *image.size, quality, sub, output.tell(), True) != output.getvalue():
                    return False
    return True


@lru_cache(maxsize=1)
def _codec():
    try:
        import _taki_stripjpeg
    except ImportError:
        logger.warning("Strip JPEG unavailable, using Pillow for full sheets")
        return None
    if max(MAX_IMAGE_BYTES, PRIVATE_IMAGE_BYTES) > _taki_stripjpeg.MAX_OUTPUT:
        logger.warning("Strip JPEG output budget too small, using Pillow for full sheets")
        return None
    try:
        if not _matches_pillow(_taki_stripjpeg):
            logger.warning("Strip JPEG differs from Pillow, using Pillow for full sheets")
            return None
    except OSError:
        logger.warning("Strip JPEG self-check failed, using Pillow for full sheets")
        return None
    return _taki_stripjpeg


def new_sheet(width: int, height: int, tile_height: int):
    """Called only after the browser geometry and tile count have been checked."""
    if (width * height >= JPEG_ONLY_PIXELS and width * tile_height <= _MAX_ROW_PIXELS
            and os.environ.get("OURNOTES_HTML_STRIPS") == "1"):
        codec = _codec()
        if codec is not None:
            return StripSheet(width, height, codec)
    return Image.new("RGB", (width, height))


class StripSheet:
    """One request owns its blocks. Only complete tile rows are committed."""

    mode = "RGB"

    def __init__(self, width, height, codec):
        self.width, self.height = width, height
        self.size = (width, height)
        self.codec = codec
        self.blocks = []
        self.row = None
        self.used = 0
        self._first_row = 0

    def add(self, tile, x, y):
        if tile.width == self.width and tile.mode == "RGB":
            return self._store(tile, y)
        if self.row is None:
            self.row = Image.new("RGB", (self.width, tile.height))
        self.row.paste(tile, (x, 0))
        if x + tile.width < self.width:
            return self
        with self.row as row:
            self.row = None
            return self._store(row, y)

    def _store(self, row, y, reserved=0):
        step = max(1, self.codec.MAX_BLOCK_PIXELS // self.width)
        start = len(self.blocks)
        # Don't fill the entire cache before detecting a noisy image. Allow
        # one dense header, then require at least 2:1 compression overall.
        pixels = max(_MAX_ROW_PIXELS, (y + row.height) * self.width)
        limit = min(_MAX_PACKED - reserved, pixels * 3 // 2)
        for top in range(0, row.height, step):
            with row.crop((0, top, self.width, min(top + step, row.height))) as part:
                rgb = part.tobytes()
                try:
                    data = self.codec.pack(rgb)
                except OSError:
                    logger.warning("Strip compression failed, restoring Pillow canvas")
                    break
                finally:
                    del rgb
                if self.used + len(data) > limit or len(self.blocks) >= self.codec.MAX_BLOCKS:
                    break
                self.blocks.append((part.height, data))
                self.used += len(data)
        else:
            return self
        # The stream cannot rewind. Restore previously committed rows, include
        # this complete row exactly once, then paste future tiles directly.
        del self.blocks[start:]
        canvas = self.materialize(y)
        try:
            canvas.paste(row, (0, y))
            return canvas
        except BaseException:
            canvas.close()
            raise

    def jpeg(self, quality, subsampling, limit, *, measure):
        return self.codec.jpeg(tuple(self.blocks), self.width, self.height, quality, subsampling, limit, measure)

    def _unpack(self, rows, data):
        pixels = self.codec.unpack(data, rows * self.width * 3)
        return Image.frombytes("RGB", (self.width, rows), pixels)

    def resize_band(self, size, start, stop):
        """Read an owned sheet once, keeping the overlap for the next band."""
        # Pillow takes float32 boxes. Rounding *after* translation can shift
        # a coefficient by one, changing the pixels (and the next JPEG size).
        top = c_float(self.height * start / size[1]).value
        bottom = c_float(self.height * stop / size[1]).value
        # Uniform padding across all bands, including the short final one.
        halo = math.ceil(3 * self.height / size[1]) + 2
        first = max(0, math.floor(top) - halo)
        end = min(self.height, math.ceil(bottom) + halo)
        # For wide, dense sheets 512 output rows can span almost the entire
        # source. Apply Pillow's horizontal pass per block before assembling
        # that window. Keep the vertical filter and its 512-row anchors intact.
        narrow = self.width * (end - first) > _MAX_ROW_PIXELS
        width = size[0] if narrow else self.width
        with Image.new("RGB", (width, end - first)) as band:
            pos = self._first_row
            for rows, data in self.blocks:
                if pos + rows > first:
                    with self._unpack(rows, data) as part:
                        if narrow:
                            with part.resize((width, rows), Image.Resampling.LANCZOS) as scaled:
                                band.paste(scaled, (0, pos - first))
                        else:
                            band.paste(part, (0, pos - first))
                pos += rows
                if pos >= end:
                    break
            if pos < end:
                raise ValueError("Incomplete strip canvas")
            # Once the next band can no longer read these rows, reuse their
            # share of the compressed-byte budget for the resized output.
            keep = self.height if stop == size[1] else math.floor(bottom) - halo
            while self.blocks and self._first_row + self.blocks[0][0] <= keep:
                rows, packed = self.blocks.pop(0)
                self.used -= len(packed)
                self._first_row += rows
            local = (0, top - first, width, bottom - first)
            return band.resize((size[0], stop - start), Image.Resampling.LANCZOS, box=local)

    def store_resized(self, band, y, source):
        """The caller supplies a full-width RGB band from resize_band."""
        return self._store(band, y, reserved=source.used)

    def materialize(self, bottom=None):
        """Release each lossless block as it is restored, before any resize."""
        bottom = self.height if bottom is None else bottom
        canvas = Image.new("RGB", self.size)
        try:
            while self.blocks:
                rows, data = self.blocks.pop()
                bottom -= rows
                with self._unpack(rows, data) as part:
                    canvas.paste(part, (0, bottom))
            if bottom != 0:
                raise ValueError("Incomplete strip canvas")
            return canvas
        except BaseException:
            canvas.close()
            raise

    def close(self):
        self.blocks.clear()
        self.used = 0
        if self.row is not None:
            self.row.close()
            self.row = None
