"""Resolve ranking media once. All URLs stop at the application loader."""
from hashlib import sha256
from io import BytesIO
import time

from ..domain.query_cancellation import thread_cancel_event
from ..domain.query_policy import CURRENT_CONTENT_DEADLINE

from .haneoka_theme import prepared_render_assets


def artwork_time(maximum):
    """Skip optional media after cancellation and reserve the final two seconds for drawing."""
    stop = thread_cancel_event.get()
    if stop is not None and stop.is_set():
        return 0
    deadline = CURRENT_CONTENT_DEADLINE.get()
    return maximum if deadline is None else max(0, min(maximum, deadline - time.monotonic() - 2))


def attach(files, image):
    """Register encoded originals or a lossless copy of an owned source image."""
    if image is None:
        return None
    if isinstance(image, bytes):
        data = image
    else:
        buf = BytesIO()
        image.save(buf, "PNG")
        data = buf.getvalue()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        extension = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        extension = "jpg"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        extension = "webp"
    else:
        raise ValueError("unsupported ranking artwork")
    key = f"/live/{sha256(data).hexdigest()}.{extension}"
    files[key] = data
    return key


def resolve(files, requests, load):
    if not load:
        return {}

    def acquire(url, size):
        image = load(url, size) if artwork_time(1) else None
        return BytesIO(image) if isinstance(image, bytes) else image

    paths = {}
    items = list(requests.items())
    for i in range(0, len(items), 12):
        with prepared_render_assets(items[i:i + 12], acquire) as images:
            for (url, _), image in images.items():
                paths[url] = attach(files, image.getvalue() if isinstance(image, BytesIO) else image)
    return paths


def region_hours(region):
    return int(region.tz.utcoffset(None).total_seconds() / 3600)


RARITY = {2: "R", 3: "SR", 4: "SSR", 10: "EX", 20: "BD"}
