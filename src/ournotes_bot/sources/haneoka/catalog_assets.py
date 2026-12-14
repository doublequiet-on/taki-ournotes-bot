# L3
# Input: Catalog/static UI paths and a verified JP/intl release identity, or a pinned image URL.
# Output: Allowlisted pinned image URLs and bounded, release-checked image bytes.
# Pos: Sources / Haneoka Catalog assets; see ../L2-2.md.
# Effects/Dependencies: Same-origin Haneoka GET; optional resource token; verifies release before return.

from urllib.parse import parse_qs, urlsplit
from contextlib import contextmanager
import os
import re

from ...domain.query_policy import CURRENT_POLICY
from .transport import ORIGIN, public_get

PREFIX = "/assets/jp/Assets/AddressableResources/"
IMAGE_PATH = re.compile(r"/assets/(?:jp|intl)/Assets/AddressableResources/"
    r"(?:Image/Jacket/(?:small/)?[A-Za-z0-9_-]+|MemberCard/[0-9]+/member_(?:full|thumbnail)|"
    r"SupportCard/[0-9]+/snap_(?:full|thumbnail)|Story/Banner/Chapter/[A-Za-z0-9_-]+|"
    r"Item/[A-Za-z0-9_-]+/item_icon_[A-Za-z0-9_-]+|Stamp/illust/stamp_illust_[A-Za-z0-9_-]+|Gacha/(?:Banner|Logo)/[A-Za-z0-9_-]+|Image/(?:Stamp|Degree)/(?:[A-Za-z0-9_-]+/){0,5}[A-Za-z0-9_-]+|Image/Event/(?:[0-9]+/(?:Top|Logo|Banner)/)?[A-Za-z0-9_-]+|Character/Skill/icon_skill_[A-Za-z0-9_]+|Band/[0-9]+/band_(?:logo|small_Icon)|Character/Image/[0-9]+/character_(?:face_icon|thumbnail|sprite))\.(?:png|webp)")
ICON_PATH = re.compile(r"/runtime/(?:jp|intl)/unity/Assets/AddressableResources/UI/Atlas/"
    r"FixUiSpriteAtlas\.spriteatlasv2/(?:CardType-(?:Red|Blue|Green|Yellow|Purple)|rank_(?:beginner|bronze|silver|gold|platinum|diamond|dream)|sp_icon_live_music_type_(?:[1-5]|99))--Sprite--?[0-9]+\.png")
MISSION_PATH = re.compile(r"/runtime/(?:jp|intl)/unity/Assets/AddressableResources/Live/Images/Atlas/"
    r"LiveAtlas\.spriteatlasv2/Icon_gekisou_(?:combo|luck|just)--Sprite--?[0-9]+\.png")


def event_banner_path(document, identity, key):
    """Read a live event image or its same-release, same-event cache projection."""
    image = document['events'][key].get('image')
    if image:
        return image
    banners = document.get('event-banners')
    if (identity.get('server', 'jp') == 'jp' and isinstance(banners, dict)
            and banners.get('identity') == identity and isinstance(banners.get('entries'), dict)):
        path = banners['entries'].get(key)
        if isinstance(path, str) and re.fullmatch(
                rf'/assets/jp/Assets/AddressableResources/Image/Event/0*{key}/Banner/[A-Za-z0-9_-]+\.(?:png|webp)', path):
            return path
    return ""


def attribute_url(marks, color, release, server="jp"):
    name = {1: "Red", 2: "Blue", 3: "Green", 4: "Yellow", 5: "Purple"}.get(color)
    path = marks.get(f"CardType-{name}.png") if isinstance(marks, dict) else None
    if not isinstance(path, str) or not path.startswith("runtime/"):
        return ""
    try:
        return asset_url(f"/runtime/{server}/" + path.removeprefix("runtime/"), release)
    except ValueError:
        return ""


def record_attribute_url(record):
    """Captured source art only; a missing Haneoka mark stays a text/color fallback."""
    catalog = getattr(record, "catalog", {})
    if catalog.get("source") == "haneoka":
        return catalog.get("attribute_icon", "")
    if hasattr(record, "jacket_url"):
        if is_catalog_asset(record.jacket_url):
            return getattr(record.traits, "attribute_icon", "")
        color = record.traits.color if record.traits else None
    else:
        color = record.card_type
    return f"https://bdon.yatta.moe/images/CardType{color}.webp" if color in range(1, 6) else ""


def asset_url(path, release):
    if (not isinstance(path, str) or not (IMAGE_PATH.fullmatch(path) or ICON_PATH.fullmatch(path) or MISSION_PATH.fullmatch(path))
            or not re.fullmatch(r"r-[a-f0-9]{20}", release)):
        raise ValueError("unverified Haneoka Catalog asset")
    return ORIGIN + path + "?release=" + release


def is_catalog_asset(url):
    try:
        parts = urlsplit(url)
        query = parse_qs(parts.query, keep_blank_values=True)
        return (parts.scheme == "https" and parts.netloc == "haneoka.org" and not parts.fragment
                and set(query) == {"release"} and len(query["release"]) == 1
                and asset_url(parts.path, query["release"][0]) == url)
    except (ValueError, TypeError):
        return False


def download_asset(url, *, timeout=12, token_file=None):
    """Download an allowlisted image, with optional resource authorization."""
    if not is_catalog_asset(url):
        raise ValueError("unverified Haneoka image URL")
    if token_file is None:
        raw, headers = public_get(url, 6_000_000, timeout)
    else:
        if getattr(CURRENT_POLICY.get(), 'haneoka_unpublished', False) is not True:
            raise PermissionError('Resource authorization is disabled for this query')
        from .catalog_access import read_token
        from .transport import authorized_get
        raw, headers = authorized_get(url, 6_000_000, timeout, read_token(token_file))
    release = parse_qs(urlsplit(url).query)["release"][0]
    if headers.get("x-haneoka-release-id") != release or not headers.get("x-haneoka-source-id"):
        raise ValueError("Haneoka image release mismatch")
    return raw


@contextmanager
def cache_lock(directory, *, exclusive):
    if os.name == 'nt':
        if exclusive:
            raise OSError('Online artwork deduplication requires POSIX directory locks')
        yield
        return
    import fcntl
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def publish(temporary, path):
    with cache_lock(path.parent, exclusive=False):
        os.replace(temporary, path)
