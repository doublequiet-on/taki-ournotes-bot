# L3: validated template input -> bounded local renderer -> one complete image.
# Chromium owns layout. Pillow only joins lossless screenshot tiles and encodes the send copy.
"""Local IPC for the optional reviewed HTML renderer. There is no remote endpoint."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import socket
import struct
import threading
import time

from PIL import Image

from . import strip_sheet
from .image_output import canvas_budget, check_geometry, encode_image
from ..domain.query_images import MAX_IMAGE_BYTES, PRIVATE_IMAGE_BYTES


@dataclass(frozen=True)
class HtmlSheet:
    template: str
    model: dict
    assets: dict[str, bytes]
    width: int
    scale: float = 1


class HtmlRenderError(ValueError):
    """The browser could not produce the requested, complete layout."""


_SLOT = threading.Lock()
_MAX_JSON = 16_000_000
_MAX_MEDIA = 96_000_000
_MAX_TILE = 32_000_000
_PROTOCOL = 1


def enabled() -> bool:
    return bool(os.environ.get("OURNOTES_HTML_SOCKET"))


def _remaining(end):
    remaining = end - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("HTML rendering deadline")
    return remaining


def _read(stream, n, end):
    buf = bytearray(n)
    rest = memoryview(buf)
    while rest:
        stream.settimeout(_remaining(end))
        count = stream.recv_into(rest)
        if not count:
            raise HtmlRenderError("Incomplete browser response")
        rest = rest[count:]
    return buf


def _frame(stream, maximum, end):
    size, = struct.unpack(">I", _read(stream, 4, end))
    if not 0 < size <= maximum:
        raise HtmlRenderError("Browser frame size")
    return _read(stream, size, end)


def _metadata(sheet):
    media = [(key, len(blob)) for key, blob in sheet.assets.items()]
    if len(media) > 4096 or sum(length for _, length in media) > _MAX_MEDIA:
        raise HtmlRenderError("Artwork exceeds per-request budget")
    head = json.dumps(dict(protocol=_PROTOCOL, template=sheet.template, model=sheet.model,
                           width=sheet.width, scale=sheet.scale, media=media),
                      ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(head) > _MAX_JSON:
        raise HtmlRenderError("Template input exceeds per-request budget")
    return head


def _combine(stream, end, private):
    info = json.loads(_frame(stream, 2048, end))
    if not isinstance(info, dict) or info.get("protocol") != _PROTOCOL:
        raise HtmlRenderError("Incorrect renderer protocol")
    if info.get("ok") is not True:
        raise HtmlRenderError("Unable to capture the full sheet")
    size = [info.get(k) for k in ("width", "height", "tileWidth", "tileHeight")]
    if any(type(v) is not int or v <= 0 for v in size):
        raise HtmlRenderError("Invalid browser geometry")
    w, h, tw, th = size
    check_geometry((w, h))
    if (tw > w or th > h or tw * th > 8_000_000
            or ((w+tw-1)//tw) * ((h+th-1)//th) > 512):
        raise HtmlRenderError("Invalid tile geometry")
    with canvas_budget(w, h):
        compressed = 0
        canvas = None
        try:
            for top in range(0, h, th):
                for left in range(0, w, tw):
                    expected = min(tw, w-left), min(th, h-top)
                    data = _frame(stream, _MAX_TILE, end)
                    compressed += len(data)
                    with io.BytesIO(data) as buffer, Image.open(buffer, formats=("PNG",)) as tile:
                        if tile.size != expected or tile.is_animated:
                            raise HtmlRenderError("Incomplete image tile")
                        if (w, h) == expected and len(data) <= (PRIVATE_IMAGE_BYTES if private else MAX_IMAGE_BYTES):
                            tile.verify()
                            return bytes(data)
                        if canvas is None:
                            canvas = strip_sheet.new_sheet(w, h, th)
                        if isinstance(canvas, strip_sheet.StripSheet):
                            canvas = canvas.add(tile, left, top)
                        else:
                            canvas.paste(tile, (left, top))
                    del data
            # For short multi-tile sheets retain sharp text when lossless PNG fits.
            limit = PRIVATE_IMAGE_BYTES if private else MAX_IMAGE_BYTES
            if compressed <= limit and w * h < strip_sheet.JPEG_ONLY_PIXELS:
                with io.BytesIO() as png:
                    canvas.save(png, format="PNG", compress_level=3)
                    if png.tell() <= limit:
                        return png.getvalue()
            return encode_image(canvas, close_input=True, strategy="sheet-private" if private else "sheet")
        finally:
            if canvas is not None:
                canvas.close()


class RenderBatch:
    """Share one successful capture among requests admitted while it was pending."""

    def __init__(self):
        self._changed = threading.Condition()
        self._key = None
        self._image = None
        self.done = threading.Event()

    def capture(self, key, produce, end):
        with self._changed:
            while self._key == key and self._image is None:
                self._changed.wait(_remaining(end))
            _remaining(end)
            if self._key == key:
                return self._image
            owner = self._key is None
            if owner:
                self._key = key
        if not owner:
            return produce()
        image = None
        try:
            image = produce()
            return image
        finally:
            # A failed producer keeps its own error. One still-live peer may
            # take over with its own deadline, including peers in the gate queue.
            with self._changed:
                if image is None:
                    self._key = None
                else:
                    self._image = image
                    self.done.set()
                self._changed.notify_all()


def render_html(sheet: HtmlSheet, *, private=False, batch=None, identity=None, deadline=None) -> bytes:
    """Send one typed result and its resolved assets. No credential or URL lookup."""
    if sheet is None:
        raise HtmlRenderError("No template for incomplete query")
    endpoint = os.environ.get("OURNOTES_HTML_SOCKET", "")
    if not Path(endpoint).is_absolute():
        raise HtmlRenderError("Renderer socket must be a local absolute path")
    header = _metadata(sheet)
    end = time.monotonic() + 100
    if batch is not None and identity is not None and not private:
        # The header includes the ordered names and lengths of every asset, the
        # model, template, scale and width. Never merge by command or URL alone.
        digest = sha256(header)
        for blob in sheet.assets.values():
            digest.update(blob)
        if deadline is not None:
            end = min(end, deadline)
        return batch.capture((endpoint, identity, digest.digest()),
                             lambda: _render(endpoint, header, sheet, end, private), end)
    return _render(endpoint, header, sheet, end, private)


def _render(endpoint, header, sheet, end, private):
    if not _SLOT.acquire(timeout=min(30, _remaining(end))):
        raise TimeoutError("HTML renderer busy")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
            stream.settimeout(_remaining(end))
            stream.connect(endpoint)
            stream.sendall(struct.pack(">I", len(header)) + header)
            for data in sheet.assets.values():
                stream.settimeout(_remaining(end))
                stream.sendall(data)
            return _combine(stream, end, private)
    finally:
        _SLOT.release()
