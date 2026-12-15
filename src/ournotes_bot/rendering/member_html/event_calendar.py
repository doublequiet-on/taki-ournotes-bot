"""Print the weeks covered by an event on the Ikka wall calendar."""
from datetime import datetime, timedelta

from ...domain.regions import CURRENT_REGION


def event_window(event, *, legacy_labels=False):
    if not event.get("startAt") or not event.get("endAt"):
        return ""
    start, end = (datetime.fromisoformat(event[key]) for key in ("startAt", "endAt"))
    if start.utcoffset() is None or end.utcoffset() is None or end < start:
        raise ValueError(f"Invalid event period for event {event['id']}")
    region = CURRENT_REGION.get()
    start, end = start.astimezone(region.tz), end.astimezone(region.tz)
    first, last = start.date(), end.date()
    week_start = first - timedelta(days=(first.weekday()+1) % 7)
    week_end = last + timedelta(days=(5-last.weekday()) % 7)
    headings = ''.join(f'<span class="week-label">{name}</span>' for name in "日一二三四五六")
    days = []
    for offset in range((week_end-week_start).days + 1):
        day = week_start + timedelta(days=offset)
        classes = ["week-date"]
        if first <= day <= last:
            classes.append("in-period")
        if day == first:
            classes.append("opens")
        if day == last:
            classes.append("closes")
        month = f'<small>{day.month}/</small>' if day.day == 1 and day != first else ''
        days.append(f'<time class="{" ".join(classes)}" datetime="{day}">{month}{day.day}</time>')
    year = str(first.year) if first.year == last.year else f"{first.year}–{last.year}"
    if legacy_labels:
        heading = f"{year} · 日本时间" if region.code == "jp" else f"{year} · {region.zone_label}"
        separator = '<i aria-hidden="true"></i>'
        labels = (f"<span>开始 {start:%H:%M}</span>", f"<span>结束 {end:%H:%M}</span>")
    else:
        heading = f"{year} 年"
        separator = '<span class="period-dash">–</span>'
        labels = ("", "")
    limits = []
    for moment, note in zip((start, end), labels):
        limits.append(f'<time datetime="{moment.isoformat(timespec="minutes")}"><b>{moment:%m.%d}</b>{note}</time>')
    return (f'<section class="event-window" data-event-id="{int(event["id"])}" aria-label="活动时间">'
            f'<div class="period-heading"><strong>活动时间</strong><span>{heading}</span></div>'
            f'<div class="period-limits">{separator.join(limits)}</div>'
            f'<div class="period-weeks">{headings}{"".join(days)}</div></section>')
