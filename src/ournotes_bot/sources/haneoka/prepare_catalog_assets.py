# L3
# Input: Validated captured catalog and an explicit persistent image-cache directory.
# Output: Complete verified artwork cache and per-release integrity manifest.
# Pos: Sources / Haneoka; deployment preparation before the service is switched.
# Effects: Anonymous allowlisted downloads, bounded workers and atomic cache writes.
"""Prepare catalog artwork without loading credentials or starting the bot."""
import hashlib
import io
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import partial
from pathlib import Path
from threading import Lock
from ...domain.regions import REGIONS

from PIL import Image
from .catalog import validate
from .catalog_assets import is_catalog_asset, download_asset, publish, asset_url
from .ranking_art import cards_for
from ..errors import ChartDataError
from ..json_validation import decode_json
from .identity import check_headers
from .transport import ORIGIN, public_get


def catalog_urls(saved, now):
    urls = set()
    def visit(value):
        if isinstance(value,str):
            if is_catalog_asset(value):urls.add(value)
        elif isinstance(value,dict):
            for child in value.values():visit(child)
        elif isinstance(value,(tuple,list)):
            for child in value:visit(child)
    # Match both public query projections rather than guessing regional URLs.
    # TW, KR and EN share one catalog; their song times differ, not their art.
    for region in (REGIONS['jp'], REGIONS['tw']):
        result = validate(saved, now, region=region)
        records, _ = result
        for group in records:
            for record in group:visit(asdict(record))
        visit(asdict(result.info))
    for server in ('jp','tw'):
        visit(cards_for(saved,server))
    # Regional band/event art is also used by the four-server rankings.
    for server,doc in saved['documents'].items():
        release=saved['identities'][server]['releaseId']
        def paths(value):
            if isinstance(value,str) and value.startswith('/assets/'):
                try:urls.add(asset_url(value,release))
                except ValueError:pass  # Non-image paths are outside this cache.
            elif isinstance(value,dict):
                for child in value.values():paths(child)
            elif isinstance(value,(tuple,list)):
                for child in value:paths(child)
        for name in ('bands','events'):paths(doc.get(name,{}))
    return tuple(sorted(urls))


def ranking_urls(saved, *, fetch=public_get):
    """Use the exact event/challenge index images consumed by ranking metadata."""
    urls=set()
    for server,ident in saved['identities'].items():
        for resource in ('events','challenge'):
            raw,headers=fetch(f"{ORIGIN}/api/v1/servers/{server}/{resource}?release={ident['releaseId']}",512_000,20)
            check_headers(headers,ident)
            entries=decode_json(raw)['entries']
            if not isinstance(entries,dict):raise ValueError('Invalid ranking image index')
            for row in entries.values():
                path=row.get('image')
                if not path:continue
                try:urls.add(asset_url(path,ident['releaseId']))
                except ValueError:continue  # Ranking enrichment also omits unsupported image paths.
    return tuple(sorted(urls))


def check_asset(raw):
    if not raw or len(raw)>6_000_000:raise ValueError('Artwork byte budget')
    with Image.open(io.BytesIO(raw)) as image:
        if image.width*image.height>20_000_000:raise ValueError('Artwork pixel budget')
        image.load()
    return hashlib.sha256(raw).hexdigest()


def atomic_write(path,raw):
    fd,name=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(raw)
        publish(name,path)
    finally:Path(name).unlink(missing_ok=True)


def store_artwork(path, raw, previous):
    # Pin the source inode before checking it. Atomic source replacements by
    # another writer cannot change the bytes we subsequently publish.
    if previous is not None and previous != path:
        with tempfile.TemporaryDirectory(dir=path.parent) as staging:
            linked = Path(staging) / 'image'
            try:
                os.link(previous, linked, follow_symlinks=False)
            except OSError:
                pass  # A missing source or a filesystem without hard links is fine.
            else:
                if not linked.is_symlink() and linked.is_file() and linked.stat().st_size == len(raw):
                    if linked.read_bytes() == raw:
                        publish(linked, path)
                        return
    atomic_write(path, raw)


def prepare(saved,cache_dir,now,*,download=None,workers=6,extra_urls=()):
    urls = tuple(sorted(set(catalog_urls(saved, now)) | set(extra_urls)))
    return prepare_urls(saved['identities'], urls, cache_dir, download=download, workers=workers)


def prepare_urls(identities, urls, cache_dir, *, download=None, workers=6):
    """Prepare exactly these release-bound paths with the existing artwork checks."""
    urls = tuple(sorted(set(urls)))
    if not all(is_catalog_asset(url) for url in urls):
        raise ValueError("Unsupported preparation image")
    cache=Path(cache_dir);cache.mkdir(parents=True,exist_ok=True)
    if download is None:
        download = partial(download_asset, cache_dir=cache)
    manifest=cache/'prepared-artwork-v1.json'
    prior={}
    if manifest.is_file():
        try:prior=json.loads(manifest.read_text('utf-8')).get('assets',{})
        except (OSError,ValueError):pass
    previous_by_digest = {}
    if not isinstance(prior, dict):
        prior = {}
    for old_url, row in prior.items():
        if isinstance(row, dict) and isinstance(row.get('sha256'), str):
            previous_by_digest[row['sha256']] = cache / (hashlib.sha256(old_url.encode()).hexdigest()+'.png')
    publish_lock = Lock()
    def one(url):
        path=cache/(hashlib.sha256(url.encode()).hexdigest()+'.png')
        if path.is_file() and path.stat().st_size<=6_000_000:
            try:
                raw=path.read_bytes();digest=check_asset(raw)
                # Adopt existing validated application cache; subsequent preparations
                # check the saved content hash as well as decoding the source image.
                if url not in prior or prior[url]['sha256']==digest:
                    with publish_lock:
                        previous_by_digest.setdefault(digest, path)
                    return url,{'sha256':digest,'bytes':len(raw),'file':path.name}
            except (OSError,ValueError,KeyError):pass
        for attempt in range(2):
            try:
                raw=download(url,timeout=45);digest=check_asset(raw)
                break
            except (OSError,ChartDataError):
                if attempt:raise
        # Downloads remain per pinned source. Share bytes only after each has
        # been checked, including when both entries first arrive in this batch.
        with publish_lock:
            store_artwork(path, raw, previous_by_digest.get(digest))
            previous_by_digest[digest] = path
        return url,{'sha256':digest,'bytes':len(raw),'file':path.name}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        assets=dict(pool.map(one,urls))
    report={'schema':1,'identities':identities,'assets':assets}
    atomic_write(manifest,json.dumps(report,ensure_ascii=False,sort_keys=True).encode('utf-8'))
    return report
