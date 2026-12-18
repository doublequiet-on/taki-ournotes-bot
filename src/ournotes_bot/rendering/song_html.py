"""HTML bindings for the reviewed song and full-score artwork."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from contextvars import copy_context
from hashlib import sha256
from io import BytesIO
from queue import Empty, SimpleQueue
from threading import Lock
from urllib.parse import urlsplit
import math

from PIL import Image

from ..data import localized_text
from ..domain.query_policy import CURRENT_POLICY
from .html_sheet import HtmlSheet
from .labels import label as ui_label
from .song_art import BANDS, COLORS, DIFFICULTIES, bpm_label, chart_slots, score_present
from .song_detail_layout import fever_spans, judged_times, timeline

_RANK = {3: "C", 4: "B", 5: "A", 6: "S", 7: "SS"}
_TASKS = {"COMBO", "JUST", "LUCK"}

_COVER_BUDGET = 8 * 1024 * 1024
_covers = OrderedDict()
_cover_bytes = 0
_cover_lock = Lock()


def _encode_png(image: Image.Image, size: tuple[int, int] | None) -> bytes:
    with closing(image), BytesIO() as stream:
        if size is not None:
            image.thumbnail(size, Image.Resampling.LANCZOS)
        image.save(stream, format="PNG", compress_level=2)
        return stream.getvalue()


def _cover_thumbnail(raw: bytes, size: tuple[int, int]) -> bytes:
    """Retain only small, encoded derivatives after resolving the current artwork."""
    global _cover_bytes
    if CURRENT_POLICY.get().haneoka_unpublished:
        return _encode_png(Image.open(BytesIO(raw)), size)
    key = sha256(raw).digest(), size
    with _cover_lock:
        if key in _covers:
            _covers.move_to_end(key)
            return _covers[key]
    blob = _encode_png(Image.open(BytesIO(raw)), size)
    with _cover_lock:
        # Another worker may have produced the same thumbnail during the resize.
        if key not in _covers and len(blob) <= _COVER_BUDGET:
            while _cover_bytes + len(blob) > _COVER_BUDGET or len(_covers) >= 128:
                _cover_bytes -= len(_covers.popitem(last=False)[1])
            _covers[key] = blob
            _cover_bytes += len(blob)
    return blob


def _asset(assets, load, url, name, size):
    if not url:
        return ""
    path = "/live/" + name + ".png"
    if path not in assets:
        result = load(url, size)
        if isinstance(result, bytes) and result:
            assets[path] = result
        elif isinstance(result, Image.Image):
            assets[path] = _encode_png(result, None)
        else:
            return ""
    return path


def _row(song, locale):
    traits = song.traits
    attr = traits.color if traits else None
    tasks = list(traits.missions or ()) if traits else []
    if not set(tasks) <= _TASKS:
        tasks = []
    charts = [{"name": name, "level": c.level if c else None, "notes": c.notes if c else None}
              for name, c in chart_slots(song)]
    return {
        "id": str(int(song.id)), "title": localized_text(song, "title", locale),
        "band": localized_text(song, "band", locale), "attr": attr if attr in COLORS else None,
        "color": ui_label(COLORS.get(attr, ""), locale), "tasks": tasks, "charts": charts,
    }


def _list_covers(urls, load, load_scope):
    """One connection scope per worker. Keep only thumbnails, never a list of originals."""
    pending = SimpleQueue()
    for url in urls:
        pending.put(url)

    def worker():
        covers = {}
        size = (256, 256)
        with load_scope():
            while True:
                try:
                    url = pending.get_nowait()
                except Empty:
                    return covers
                image = load(url, size)
                if isinstance(image, bytes) and image:
                    covers[url] = _cover_thumbnail(image, size)
                elif isinstance(image, Image.Image):
                    covers[url] = _encode_png(image, size)

    if len(urls) < 2:
        return worker() if urls else {}
    count = min(4, len(urls))
    with ThreadPoolExecutor(max_workers=count) as pool:
        jobs = [pool.submit(copy_context().run, worker) for _ in range(count)]
        return {url: data for job in jobs for url, data in job.result().items()}


def build_song_list(songs, query, locale="zh", *, load, notice="", load_scope=nullcontext, date_label=""):
    """Preserve query order and one image, even when a catalog row has no artwork."""
    rows, assets, urls = [], {}, []
    for song in songs:
        row = _row(song, locale)
        row["number"] = len(rows) + 1
        urls.append(song.jacket_url)
        rows.append(row)
    if not rows:
        return None
    covers = _list_covers(dict.fromkeys(filter(None, urls)), load, load_scope)
    for row, url in zip(rows, urls):
        row["cover"] = ""
        if url in covers:
            path = "/live/cover-" + row["id"] + ".png"
            assets[path] = covers[url]
            row["cover"] = path
    model = {"rows": rows, "notice": notice, "locale": locale}
    if date_label:
        model["dateLabel"] = date_label
    return HtmlSheet("song", model, assets, 1024, 2)


def _related(song, locale, assets, load):
    result = []
    for event in song.catalog.get("song_events", ()):
        eid = int(event["id"])
        result.append({
            "id": eid, "title": event.get("titles", {}).get(locale) or event["title"],
            "mode": event["mode"], "start": event["start"], "end": event["end"],
            "normalAt": event["normal"], "early": bool(event["normal"]),
            "regular": song.traits.color if song.traits else None, "attr": event["attribute"],
            "bands": [{"label": name, "logo": BANDS.get(name)} for name in event["bands"]],
            "bonuses": list(event["colors"]),
            "banner": _asset(assets, load, event.get("image"), f"event-{eid}", (605, 262)),
        })
    return result


def _rewards(song, locale, assets, load):
    ranks = {r["scoreRank"]: r["requiredScore"] for r in song.catalog.get("score_ranks", ())}
    images = {}

    def item(row):
        url = row.get("image")
        if url and url not in images:
            images[url] = _asset(assets, load, url, f"reward-{len(images)}", (75, 75))
            if not images[url]:
                basename = urlsplit(url).path.rsplit("/", 1)[-1]
                images[url] = {"item_icon_star.png": "assets/item1.png",
                               "item_icon_coin.png": "assets/item3.png"}.get(basename, "")
        labels = row.get("label", {})
        return {"label": labels.get(locale) or labels.get("ja", ""), "image": images.get(url, ""),
                "amount": row["count"]}

    score = [{**item(r), "rank": _RANK[r["tier"]], "target": ranks.get(r["tier"])}
             for r in song.catalog.get("score_rewards", ()) if r["tier"] in _RANK]
    combo = []
    table = song.catalog.get("combo_rewards", {})
    if table:
        for name, chart in chart_slots(song):
            rewards = {r["tier"]: r for r in table.get(name.lower(), ())}
            notes = chart.notes if chart else None
            combo.append([
                {**item(rewards[t]), "target": math.ceil(notes * (t + 1) / 4) if notes is not None else None}
                if t in rewards else None for t in range(4)
            ])
    return score, combo


def build_song_detail(song, score, locale="zh", *, load, band_logos=(), notice=""):
    if not score_present(score) or not song.jacket_url:
        return None
    row = _row(song, locale)
    data = timeline(score)
    if not data or not data["density"] or not data["windows"] or not data["last"] or not any(
            chart["level"] is not None for chart in row["charts"]):
        return None
    assets = {}
    cover = _asset(assets, load, song.jacket_url, "cover-" + row["id"], (513, 513))
    if not cover:
        return None
    row.update(
        cover=cover, credits=[localized_text(song, k, locale) for k in ("lyricist", "composer", "arranger")],
        bpm=bpm_label(score["events"]["bpm"]), duration=song.catalog.get("duration_ms"),
        published=song.catalog.get("available_at", song.start_at) or "—",
        events=_related(song, locale, assets, load), skillSeconds=5, last=data["last"],
        windows=data["windows"], density=data["density"], fever=data["fever"],
    )
    row["score"], row["combo"] = _rewards(song, locale, assets, load)
    names = {str(key): ui_label(name, locale) for key, name in COLORS.items()}
    return HtmlSheet("song", {"detail": row, "notice": notice, "attributes": names}, assets, 720, 2)


def build_chart(song, charts, score, preview, locale="zh", *, load, notice="", mirror=False, skill_durations=()):
    """The selected difficulty is the exact preview prepared by the query entry point."""
    from .chart_layout import _columns

    chart = next((c for c in charts if c.difficulty == preview), None)
    if not chart or preview not in DIFFICULTIES or not score_present(score) or not song.jacket_url:
        return None
    events, notes = score["events"], score["notes"]
    skills = sorted(events.get("skill", ()))
    if skill_durations and len(skill_durations) != len(skills):
        raise ValueError("Skill-window count differs from source skill events")
    end = max((p["t"] for n in notes for p in n.get("node", [n])), default=0)
    columns, _ = _columns(events, notes, end)
    if not columns:
        return None
    signatures = events.get("sig") or [{"t": 0, "sig": [4, 4]}]
    if any(not all(v > 0 for v in row["sig"]) for row in signatures) or signatures[0]["t"] != 0:
        return None
    times = judged_times(score)
    if times is None:
        return None
    assets = {}
    cover = _asset(assets, load, song.jacket_url, "cover", (566, 566))
    if not cover:
        return None
    row = _row(song, locale)
    record = {
        "id": row["id"], "title": row["title"], "missions": row["tasks"], "cover": cover,
        "difficulty": preview, "level": chart.level, "count": len(times), "end": end,
        "judgmentsMs": [round(x * 1000) for x in times], "notes": notes,
        "events": {"bpm": events["bpm"], "skill": skills, "sig": signatures, "fever": fever_spans(events)},
    }
    band = row["band"]
    info = {"band": band, "mark": "crychic" if band == "CRYCHIC" else BANDS.get(band), "attr": row["attr"]}
    options = {"mirror": bool(mirror), "seconds": list(skill_durations) if skill_durations else None}
    return HtmlSheet("chart", {"song": record, "info": info, "options": options, "notice": notice},
                     assets, 288 + 240 * len(columns), 3)
