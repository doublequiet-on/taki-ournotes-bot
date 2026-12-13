"""HTML bindings for the reviewed song and full-score artwork."""
from io import BytesIO
from urllib.parse import urlsplit
import math

from PIL import Image

from ..data import localized_text
from .html_sheet import HtmlSheet
from .song_art import BANDS, COLORS, DIFFICULTIES, bpm_label, score_present
from .song_detail_layout import fever_spans, judged_times, timeline

_RANK = {3: "C", 4: "B", 5: "A", 6: "S", 7: "SS"}
_TASKS = {"COMBO", "JUST", "LUCK"}


def _asset(assets, load, url, name, size, *, thumbnail=False):
    if not url:
        return ""
    path = "/live/" + name + ".png"
    if path not in assets:
        result = load(url, size)
        if thumbnail and isinstance(result, bytes) and result:
            result = Image.open(BytesIO(result))
        if isinstance(result, bytes) and result:
            assets[path] = result
        elif isinstance(result, Image.Image):
            with result, BytesIO() as stream:
                if thumbnail:
                    result.thumbnail(size, Image.Resampling.LANCZOS)
                result.save(stream, format="PNG", compress_level=2)
                assets[path] = stream.getvalue()
        else:
            return ""
    return path


def _row(song, locale):
    traits = song.traits
    attr = traits.color if traits else None
    tasks = list(traits.missions or ()) if traits else []
    if not set(tasks) <= _TASKS:
        tasks = []
    charts = [{"name": c.difficulty, "level": c.level, "notes": c.notes}
              for c in song.charts if c.difficulty in DIFFICULTIES]
    return {
        "id": str(int(song.id)), "title": localized_text(song, "title", locale),
        "band": localized_text(song, "band", locale), "attr": attr if attr in COLORS else None,
        "color": COLORS.get(attr, ""), "tasks": tasks, "charts": charts,
    }


def build_song_list(songs, query, locale="zh", *, load, notice=""):
    """Preserve query order and one image, even when a catalog row has no artwork."""
    rows, assets = [], {}
    for song in songs:
        row = _row(song, locale)
        row["cover"] = _asset(assets, load, song.jacket_url, "cover-" + row["id"], (256, 256), thumbnail=True)
        rows.append(row)
    if not rows:
        return None
    return HtmlSheet("song", {"rows": rows, "notice": notice}, assets, 1024, 2)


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
        for chart in song.charts:
            rewards = {r["tier"]: r for r in table.get(chart.difficulty.lower(), ())}
            combo.append([
                {**item(rewards[t]), "target": math.ceil(chart.notes * (t + 1) / 4) if chart.notes is not None else None}
                if t in rewards else None for t in range(4)
            ])
    return score, combo


def build_song_detail(song, score, locale="zh", *, load, band_logos=(), notice=""):
    if not score_present(score) or not song.jacket_url:
        return None
    row = _row(song, locale)
    data = timeline(score)
    if not data or not data["density"] or not data["windows"] or not data["last"] or not row["charts"]:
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
    return HtmlSheet("song", {"detail": row, "notice": notice}, assets, 720, 2)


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
