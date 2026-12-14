# L3
# Input: 内部 Pillow Image.Image、可选视图尺寸／质量档；close_input 明确是否接管画布，字节上限共享。
# Output: encode_query_image 保留合规的本地 PNG/JPEG，超限返回整图 JPEG 副本；encode_image 接管的画布在成功／失败后关闭。
# Pos: Rendering / Core 的统一整图编码器；见 L2-2-Core.md。
# Effects/Dependencies: CPU／内存缩放与编码；临时图像及时关闭，Linux 大图在绘图作用域结束后尝试归还空闲页；不可用时降级；不落盘或上传图片。

"""Transport-independent image encoding budget for every query renderer.

These are Taki's conservative upload budgets, not claims about QQ hard limits.
Keep the whole image and prefer JPEG quality reduction before further resizing.
"""
from contextlib import nullcontext
import io
import logging
import math
import ctypes
import sys
import threading
from functools import lru_cache, wraps
from dataclasses import dataclass

from PIL import Image

from . import strip_sheet
from .strip_sheet import StripSheet
from ..domain.query_images import MAX_IMAGE_BYTES, MAX_IMAGE_EDGE, MAX_IMAGE_PIXELS, PRIVATE_IMAGE_BYTES

MAX_MASTER_BYTES = 128_000_000
_master_lock = threading.RLock()
# 4:4:4 optimized JPEG needs an extra whole-image coefficient buffer. Two
# concurrent large sheets can exhaust the process even if the final bytes fit.
_LARGE_CANVAS = 30_000_000
RECLAIM_MIN_PIXELS = 2_000_000
logger = logging.getLogger("ournotes_bot.image_output")
_render_state = threading.local()


def canvas_budget(width: int, height: int):
    """Share the full-sheet slot with re-encoding a private send copy."""
    return _master_lock if width * height >= _LARGE_CANVAS else nullcontext()


@lru_cache(maxsize=1)
def _malloc_trim():
    if sys.platform != "linux":
        return None
    try:
        trim = ctypes.CDLL(None).malloc_trim
        trim.argtypes = [ctypes.c_size_t]
        trim.restype = ctypes.c_int
        return trim
    except (AttributeError, OSError):
        return None


def _release_image_memory(pixels: int) -> None:
    if pixels < RECLAIM_MIN_PIXELS:
        return
    try:
        trim = _malloc_trim()
        if trim is not None:
            trim(0)
    except Exception:
        # Reclamation is optional and must never hide an image or its error.
        pass


def reclaim_after_render(render):
    """Wait for drawing handles to leave scope before reclaiming large canvases."""
    @wraps(render)
    def wrapped(*args, **kwargs):
        depth = getattr(_render_state, "depth", 0)
        if not depth:
            _render_state.pixels = 0
        _render_state.depth = depth + 1
        try:
            return render(*args, **kwargs)
        finally:
            _render_state.depth = depth
            if not depth:
                pixels = _render_state.pixels
                _render_state.pixels = 0
                _release_image_memory(pixels)
    return wrapped


class ImageBudgetError(ValueError):
    """The native layout cannot fit its configured dimensions or byte budget."""


@dataclass(frozen=True)
class EncodingAttempt:
    format: str
    parameters: tuple
    bytes: int | None
    failure: str | None = None


@dataclass(frozen=True)
class EncodedImage:
    data: bytes
    format: str
    mime: str
    size: tuple[int, int]
    attempts: tuple[EncodingAttempt, ...]


def check_geometry(size, *, max_pixels=None, max_edge=None):
    width, height = size
    if max(size) > (MAX_IMAGE_EDGE if max_edge is None else max_edge) or width * height > (MAX_IMAGE_PIXELS if max_pixels is None else max_pixels):
        raise ImageBudgetError("Readable canvas exceeds the dimension budget")


def encode_query_image(master: bytes, *, private: bool = False) -> bytes:
    """Turn a single local PNG/JPEG master into a send copy without modifying the master."""
    if not 0 < len(master) <= MAX_MASTER_BYTES:
        raise ImageBudgetError("Query master exceeds the file budget")
    limit = PRIVATE_IMAGE_BYTES if private else MAX_IMAGE_BYTES
    try:
        with _master_lock, io.BytesIO(master) as source, Image.open(source, formats=("PNG", "JPEG")) as image:
            check_geometry(image.size)
            if getattr(image, "is_animated", False):
                raise ImageBudgetError("A query master must contain one still image")
            if len(master) <= limit:
                image.verify()
                return master
            return encode_image(image, close_input=True, strategy="private" if private else "legacy")
    except Image.DecompressionBombError as exc:
        raise ImageBudgetError("Query master exceeds the pixel budget") from exc


def encode_image(image: Image.Image | StripSheet, *, close_input: bool = False,
                 preserve_size: bool = False, max_pixels: int | None = None,
                 max_edge: int | None = None, quality_steps: tuple[int, ...] = (95, 90, 88),
                 strategy: str = "legacy") -> bytes:
    """Compatible bytes API; PNG-first requires an explicit strategy argument."""
    return encode_image_result(image, close_input=close_input, preserve_size=preserve_size,
                               max_pixels=max_pixels, max_edge=max_edge,
                               quality_steps=quality_steps, strategy=strategy,
                               _abort_over_budget=True).data


def _scale_copy(working, size):
    """Use the same full-image coordinates for each strip, without a giant scratch buffer."""
    if working.width * working.height < _LARGE_CANVAS:
        return working.resize(size, Image.Resampling.LANCZOS)
    width, height = size
    striped = isinstance(working, StripSheet)
    # A resized band is already full width. Only incoming browser tiles need
    # the separate row-assembly budget.
    if striped and width * height >= max(_LARGE_CANVAS, strip_sheet.JPEG_ONLY_PIXELS):
        result = StripSheet(width, height, working.codec)
    else:
        result = Image.new("RGB", size)
    try:
        for top in range(0, height, 512):
            bottom = min(top + 512, height)
            box = (0, working.height * top / height, working.width, working.height * bottom / height)
            shape = width, bottom - top
            if striped:
                band = working.resize_band(shape, box[1], box[3])
            else:
                band = working.resize(shape, Image.Resampling.LANCZOS, box=box)
            with band:
                if isinstance(result, StripSheet):
                    result = result.add(band, 0, top)
                else:
                    result.paste(band, (0, top))
        return result
    except BaseException:
        result.close()
        raise


class _ByteBudgetExceeded(Exception):
    """An intermediate JPEG profile cannot fit, even before its final write."""


class _BoundedBytesIO(io.BytesIO):
    def __init__(self, limit: int):
        super().__init__()
        self._limit = limit

    def write(self, data):
        if self.tell() + len(data) > self._limit:
            raise _ByteBudgetExceeded
        return super().write(data)


def _jpeg_attempt(quality, subsampling, optimized, size, failure):
    return EncodingAttempt("JPEG", (("quality", quality), ("subsampling", subsampling),
                                    ("optimize", optimized)), size, failure)


def _pillow_jpeg(image, quality, subsampling, optimized, cap, attempts):
    """Retry a failed optimized save with a fresh buffer, as before."""
    for optimize in ((True, False) if optimized else (False,)):
        with (_BoundedBytesIO(cap) if cap is not None else io.BytesIO()) as out:
            try:
                image.save(out, format="JPEG", quality=quality, subsampling=subsampling, optimize=optimize)
            except _ByteBudgetExceeded:
                return None, optimize
            except OSError as exc:
                attempts.append(_jpeg_attempt(quality, subsampling, optimize, None, type(exc).__name__))
                if not optimize:
                    raise
                continue
            return out.getvalue(), optimize


def encode_image_result(image: Image.Image | StripSheet, *, close_input: bool = False,
                 preserve_size: bool = False, max_pixels: int | None = None,
                 max_edge: int | None = None, quality_steps: tuple[int, ...] = (95, 90, 88),
                 strategy: str = "legacy", _abort_over_budget: bool = False) -> EncodedImage:
    """Borrow by default; per-render dimensions never relax the shared byte cap."""
    original = image.size
    working = image
    attempts = []
    def result(blob, format, size):
        return EncodedImage(blob, format, "image/png" if format == "PNG" else "image/jpeg", size, tuple(attempts))
    try:
        if strategy not in {"legacy", "png-first", "art", "private", "sheet", "sheet-private"}:
            raise ValueError("Unknown encoding strategy")
        if isinstance(image, StripSheet) and (
            not close_input or strategy not in ("sheet", "sheet-private") or preserve_size
            or max_pixels is not None or max_edge is not None
        ):
            raise ValueError("Strip storage is internal to owned HTML sheets")
        if strategy == "art":
            max_edge, max_pixels = 8192, 12_000_000
        byte_limit = {"art": 3_000_000, "private": PRIVATE_IMAGE_BYTES,
                      "sheet-private": PRIVATE_IMAGE_BYTES}.get(strategy, MAX_IMAGE_BYTES)
        if strategy == "png-first" and not preserve_size:
            raise ValueError("PNG-first requires a native-size canvas")
        if preserve_size:
            check_geometry(original, max_pixels=max_pixels, max_edge=max_edge)
        if strategy == "png-first":
            with io.BytesIO() as out:
                try:
                    image.save(out, format="PNG")
                except OSError as exc:
                    attempts.append(EncodingAttempt("PNG", (), None, type(exc).__name__))
                    raise
                blob = out.getvalue()
            attempts.append(EncodingAttempt("PNG", (), len(blob), "byte_budget" if len(blob) > byte_limit else None))
            if len(blob) <= byte_limit:
                return result(blob, "PNG", original)
            del blob
        if image.mode != "RGB":
            working = Image.new("RGB", image.size, "white")
            if "A" in image.getbands():
                with image.getchannel("A") as alpha:
                    working.paste(image, mask=alpha)
            else:
                working.paste(image)
        factor = min(1, (MAX_IMAGE_EDGE if max_edge is None else max_edge) / max(working.size),
                     math.sqrt((MAX_IMAGE_PIXELS if max_pixels is None else max_pixels) / (working.width * working.height)))
        if preserve_size and factor < 1:
            raise ImageBudgetError("Readable canvas exceeds the dimension budget")
        if factor < 1:
            resized = working.resize((max(1, int(working.width * factor)), max(1, int(working.height * factor))), Image.Resampling.LANCZOS)
            if working is not image or close_input:
                working.close()
            working = resized
        if preserve_size:
            profiles = tuple((q, 0) for q in quality_steps)
        elif strategy == "art":
            profiles = ((95, 0), (88, 0), (82, 1), (76, 1))
        else:
            profiles = ((95, 0), (92, 0), (90, 0), (88, 0), (92, 2), (90, 2), (88, 2))
        large = working.width * working.height >= _LARGE_CANVAS
        if large and not preserve_size and strategy in ("legacy", "private", "sheet", "sheet-private"):
            # Streaming has a little more overhead. Exhaust the full-resolution
            # choices before scaling the image.
            profiles += ((86, 2), (84, 2))
            if strategy in ("sheet", "sheet-private"):
                # In dense tables a smaller type size costs more legibility than
                # moderate JPEG compression. Try the native pixel grid first.
                profiles += ((80, 2), (78, 2), (76, 2), (72, 2))
        for attempt in range(8):
            # A private copy comes from a JPEG/PNG master. Test the smallest
            # full-size profile first when the canvas alone exceeds 120 MB.
            large = working.width * working.height >= _LARGE_CANVAS
            probe = large and strategy in ("private", "sheet-private")
            fallback = None
            choices = profiles[-1:] + profiles[:-1] if probe else profiles
            early_stop = _abort_over_budget and large and strategy == "sheet" and not preserve_size
            for index, (quality, subsampling) in enumerate(choices):
                # Only the private probe or last public profile sets the scale.
                measure = index == (0 if probe else len(choices) - 1)
                optimized = not large
                if isinstance(working, StripSheet):
                    try:
                        blob = working.jpeg(quality, subsampling, byte_limit, measure=measure or not _abort_over_budget)
                    except OSError:
                        logger.warning("Strip JPEG failed, retrying current profile with Pillow")
                        working = working.materialize()
                if not isinstance(working, StripSheet):
                    cap = byte_limit if early_stop and not measure else None
                    blob, optimized = _pillow_jpeg(working, quality, subsampling, optimized, cap, attempts)

                # A losing native profile returns a count if needed, otherwise
                # None. Never retain an oversized JPEG just to decide the ratio.
                size = len(blob) if isinstance(blob, bytes) else blob
                fits = size is not None and size <= byte_limit
                attempts.append(_jpeg_attempt(quality, subsampling, optimized, size, None if fits else "byte_budget"))
                if not fits:
                    del blob
                    if measure:
                        last_size = size
                        break
                    continue
                if probe and index == 0:
                    fallback = blob
                    continue
                logger.debug("图片编码 %sx%s -> %sx%s quality=%d bytes=%d", *original, *working.size, quality, size)
                return result(blob, "JPEG", working.size)
            if fallback is not None:
                return result(fallback, "JPEG", working.size)
            if preserve_size:
                raise ImageBudgetError("Readable canvas exceeds the byte budget")
            # Scaling is uniform; never crop content, drop rows or split sends.
            ratio = min(.85, math.sqrt(byte_limit / last_size) * .95)
            resized = _scale_copy(working, (max(1, int(working.width * ratio)), max(1, int(working.height * ratio))))
            if working is not image or close_input:
                working.close()
                if isinstance(working, StripSheet) and not isinstance(resized, StripSheet):
                    # The next optimized Pillow save may allocate a full set of
                    # DCT coefficients. Give back the released blocks first.
                    _release_image_memory(working.width * working.height)
            working = resized
        raise ValueError("Image could not fit the output budget")
    except Exception as exc:
        exc.encoding_attempts = tuple(attempts)
        raise
    finally:
        if working is not image:
            working.close()
        if close_input:
            image.close()
            pixels = original[0] * original[1]
            if getattr(_render_state, "depth", 0):
                _render_state.pixels = max(_render_state.pixels, pixels)
            else:
                _release_image_memory(pixels)
