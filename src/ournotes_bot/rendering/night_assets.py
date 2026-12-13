"""Read the reviewed UI artwork for a release. Never derive paths from query text."""
from functools import lru_cache
import hashlib
from io import BytesIO
import logging
from pathlib import Path

from PIL import Image, ImageOps

from ..config import runtime_data_dir

logger = logging.getLogger(__name__)
DIRECTORY = "night-art-v1"
_INDEX = Path(__file__).with_name("assets") / "night-art.txt"
ASSETS = {name: digest for digest, name in
          (line.split("  ", 1) for line in _INDEX.read_text("utf-8").splitlines() if line)}
SMALL = 128 * 1024


def _read(path):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != path.stem:
        raise ValueError("artwork digest mismatch")
    return raw


@lru_cache(maxsize=128)
def _small(path):
    return _read(path)


def icon(name, size, *, stretch=False):
    """Return a new, centered RGBA image, or None when the optional pack is absent."""
    digest = ASSETS.get(name)
    if digest is None:
        return None
    path = runtime_data_dir() / DIRECTORY / digest
    try:
        raw = _small(path) if path.stat().st_size <= SMALL else _read(path)
        with Image.open(BytesIO(raw)) as source:
            with source.convert("RGBA") as art:
                if stretch:
                    return art.resize(size, Image.Resampling.LANCZOS)
                return ImageOps.pad(art, size, method=Image.Resampling.LANCZOS,
                                    color=(0, 0, 0, 0))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("读取定稿素材失败 asset=%s type=%s", name, type(exc).__name__)
        return None
