"""Build a detail sheet from a reviewed card receipt; stdout is the renderer protocol."""
from calendar import monthrange
from ctypes import c_float
from datetime import date
from html import escape
from pathlib import Path
from urllib.parse import quote
import json
import re
import sys

from event_calendar import event_window
from seats import compact_bonus_items, cultivation_breakdown, ruler_row
from skills import gekisou_duration, original_effects, relation_name, sections, skill_effects, skill_name, title_text

GEAR = {1: "mic", 2: "ultratone", 3: "potbelly", 4: "bass", 5: "snare",
        11: "arale", 12: "nonoka", 13: "ritsu", 14: "miyako", 15: "yuno",
        16: "hotaru", 17: "natsume", 18: "nagi", 19: "mahoro", 20: "houka"}


def media(name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.(?:webp|png|jpe?g)", name):
        raise ValueError(f"Expected a media file name, got {name!r}")
    return "/media/" + quote(name)


def img(cls, name, alt=""):
    return f'<img class="{cls}" src="{media(name)}" alt="{escape(alt)}">'


def colour(value):
    if not re.fullmatch(r"#[a-fA-F0-9]{6}", value):
        raise ValueError(f"Invalid colour {value!r}")
    return value


def birthday_title(title):
    title = title.replace("Happy Birthday", '<span class="birthday-greeting" lang="en">Happy Birthday</span>')
    return re.sub(r'(?<=</span> )(\d{2}-\d{2})(?!\d)', r'<span class="birthday-years">\1</span>', title)


def related(card, *, event_dates=False, caption_pool_ids=True, legacy_calendar_labels=False):
    groups = []
    ikka = card["bandId"] == 5
    for kind, label in (("events", "关联活动"), ("gachas", "关联卡池")):
        items = card["relations"][kind]
        if not items:
            continue
        event = kind == "events"
        pool_list = ikka and not event and len(items) > 1
        photo_id = ikka and not event and caption_pool_ids
        group_bonus = event and all(r.get("role") == "加成" for r in items)
        if group_bonus:
            label = "加成活动"
        entries = []
        for index, rec in enumerate(items):
            serial = f'<span class="relation-id">ID {int(rec["id"])}</span>'
            name = relation_name(rec["name"], not event, keep_ticket=pool_list)
            title = f'<span class="relation-name">{name}</span>'
            mew = card["bandId"] == 3
            millsage = card["bandId"] == 4
            if millsage or (photo_id and not pool_list and not card["relations"]["events"]):
                title = birthday_title(title)
            role = rec.get("role")
            if millsage and not event and role == "当期精选":
                role = None
            print_note = millsage and not event and (rec.get("role") or rec.get("isReward"))
            stub = ikka and not event and not pool_list and not photo_id
            caption_text = title if stub or photo_id else (title + serial if mew or millsage else serial + title)
            caption = f'<div class="relation-caption">{caption_text}</div>'
            if print_note:
                caption = f'<div class="relation-caption">{title}</div>'
            banner = img("relation-banner", rec["banner"])
            if millsage:
                banner = f'<span class="piano-print">{banner}</span>'
            elif event:
                banner = f'<span class="clipping">{banner}</span>'
            elif photo_id:
                banner = f'<figure class="pool-photo">{banner}<figcaption>{serial}</figcaption></figure>'
            pieces = [caption, banner] if mew else [banner, caption]
            if event_dates and event and index:
                pieces.insert(0, event_window(rec, legacy_labels=legacy_calendar_labels))
            roles = []
            if rec.get("isReward"):
                roles.append(rec.get("rewardLabel", "活动奖励"))
            if role and not group_bonus and role not in roles:
                roles.append(role)
            if roles:
                role_text = escape("、".join(roles))
                if print_note:
                    pieces.append(f'<p class="event-role print-note"><span>{role_text}</span>{serial}</p>')
                else:
                    pieces.append(f'<p class="event-role">{role_text}</p>')
            elif print_note:
                pieces.append(f'<p class="print-note">{serial}</p>')
            targets = []
            for key, target_label in (("attributes","属性"), ("bands","乐队")):
                items = rec.get("targets", {}).get(key, [])
                labels = ''.join(img("", item["image"], item["name"]) for item in items)
                if labels:
                    targets.append(f'<span class="target-group"><span>{target_label}</span>{labels}</span>')
            if targets:
                pieces.append('<div class="event-targets">' + ''.join(targets) + '</div>')
            if millsage and event:
                program = ''.join(pieces)
                pieces = [f'<div class="event-desk"><div class="program-sheet">{program}</div></div>']
            bonus = rec.get("cardBonuses")
            if bonus:
                sign = "" if ikka else "+"
                unit = '<span class="bonus-unit">%</span>' if ikka else '%'
                scope = '<wbr>'.join(f'<span class="bonus-scope-part">{escape(part)}{sep}</span>'
                                     for part, sep in re.findall(r"([^、]+)(、?)", bonus["scope"]))
                rows = []
                for row in bonus["rows"]:
                    if len(row["values"]) != 5:
                        raise ValueError("Expected five awakening bonuses")
                    css = ' class="included"' if row["name"] == "其中专属" else ''
                    if millsage:
                        cells = ''.join(f'<td><span class="key-value"><small>+</small>{escape(str(v))}<small>%</small></span></td>'
                                        for v in row["values"])
                    else:
                        cells = ''.join(f'<td>{sign}{escape(str(v))}{unit}</td>' for v in row["values"])
                    rows.append(f'<tr{css}><th scope="row">{escape(row["name"])}</th>{cells}</tr>')
                ranks = ''.join(f'<th scope="col">{n}</th>' for n in range(5))
                pieces.append(f'<table class="bonus-table"><caption>{scope}</caption><thead><tr><th scope="col">觉醒次数</th>{ranks}</tr></thead><tbody>{"".join(rows)}</tbody></table>')
            entry = '<dd>' + ''.join(pieces) + '</dd>'
            if stub:
                groups.append(f'<div class="gachas flyer-stub"><dt>{serial}<span class="stub-title">{label}</span></dt>{entry}</div>')
            else:
                entries.append(entry)
        if entries:
            group_class = "gachas pool-list" if pool_list else kind
            groups.append(f'<div class="{group_class}"><dt>{label}</dt>{"".join(entries)}</div>')
    return ''.join(groups)


def petal_reading(stat, max_level):
    name = escape(stat["label"])
    petal, name_at, first_at, max_at = {
        "表演": ("performance", (74, 63), (63, 44), (57, 25)),
        "技巧": ("technique", (179, 72), (185, 52), (194, 32)),
        "形象": ("visual", (123, 31), (128.5, 6), (126, -14.5)),
    }[stat["label"]]
    return f'''<g class="petal-reading" data-petal="{petal}" role="group"
      aria-label="{name}，Lv.1 {stat["initial"]:,}，Lv.{max_level} {stat["max"]:,}" style="--stat:{stat["color"]}">
      <text class="petal-name" x="{name_at[0]}" y="{name_at[1]}">{name}</text>
      <text class="initial-reading" x="{first_at[0]}" y="{first_at[1]}">{stat["initial"]:,}</text>
      <text class="max-reading" x="{max_at[0]}" y="{max_at[1]}">{stat["max"]:,}</text>
    </g>'''


def millsage_numbers(c):
    stats = c["stats"]
    initial = sum(stat["initial"] for stat in stats)
    maximum = sum(stat["max"] for stat in stats)
    readings = ''.join(petal_reading(stat, c["maxLevel"]) for stat in stats)
    specimen = (Path(__file__).parent / "millsage" / "lily-specimen.svg").read_text(encoding="utf-8")
    specimen = specimen.replace('href="lily-field.svg#', 'href="/millsage/lily-field.svg#')
    g = c["cultivation"]
    return f'''<section class="numbers"><div class="stats">
      <header class="specimen-heading"><h2>等级基础值</h2><span class="specimen-key"><span>Lv.{c["maxLevel"]}</span><span>Lv.1</span></span></header>
      <svg class="lily-readings" viewBox="-3 -67 246 332" role="group" aria-label="百合压花上的属性与培养值">
        {specimen}
        <defs>
          <linearGradient id="performance-ink" gradientUnits="userSpaceOnUse" x1="26" y1="5" x2="99" y2="73">
            <stop stop-color="#625562" stop-opacity=".9"/>
            <stop offset=".52" stop-color="#4e4854" stop-opacity=".94"/>
            <stop offset="1" stop-color="#474641" stop-opacity=".95"/>
          </linearGradient>
          <linearGradient id="visual-ink" href="#performance-ink" x1="118" y1="-43" x2="124" y2="52"/>
          <linearGradient id="technique-ink" href="#performance-ink" x1="219" y1="17" x2="150" y2="87"/>
          <linearGradient id="training-ink" href="#performance-ink" x1="17" y1="165" x2="105" y2="98"/>
          <linearGradient id="awakening-ink" href="#performance-ink" x1="226" y1="138" x2="139" y2="97"/>
          <linearGradient id="full-bloom-ink" href="#performance-ink" x1="94" y1="210" x2="119" y2="115"/>
        </defs>
        {readings}
        <g class="cultivation" text-anchor="middle">
          <g class="growth-bonuses" data-petal="training"><text x="47" y="129">特训 {g["trainingStage"]-1} 次</text>
            <text class="gain-value" x="34.5" y="147.5">+{g["trainingBonus"]:,}</text></g>
          <g class="growth-bonuses" data-petal="awakening"><text x="187" y="106">觉醒 {g["awakeningStage"]-1} 次</text>
            <text class="gain-value" x="204" y="123">+{g["awakeningBonus"]:,}</text></g>
          <g class="growth-total" data-petal="full-bloom"><text x="130" y="159">满培养综合力</text>
            <text class="full-value" x="111" y="182">{g["total"]:,}</text></g>
        </g>
        <g class="base-reading" aria-label="基础综合力，Lv.1 {initial:,}，Lv.{c["maxLevel"]} {maximum:,}">
          <text x="5" y="243">基础综合力</text>
          <text class="initial-total" x="84" y="239">{initial:,}</text>
          <text class="total" x="157" y="237">{maximum:,}</text>
        </g>
      </svg></div></section>'''


def debut_calendar_head(debut):
    # The archived editions circle only the card's JP debut.
    try:
        issued = date.fromisoformat(debut or "")
    except ValueError:
        return '<div class="calendar-head" aria-hidden="true"></div>'
    first_weekday, days = monthrange(issued.year, issued.month)
    first_column = (first_weekday + 1) % 7 + 1  # Sunday at the left, as on the printed leaf.
    weekdays = ''.join(f'<span class="cal-dow">{weekday}</span>' for weekday in "日月火水木金土")
    cells = []
    for day in range(1, days + 1):
        start = f' style="grid-column-start:{first_column}"' if day == 1 else ''
        css = "cal-cell debut-day" if day == issued.day else "cal-cell"
        cells.append(f'<span class="{css}"{start}>{day}</span>')
    return (f'<div class="calendar-head"><time class="cal-date" datetime="{issued.isoformat()}">'
            f'<span class="cal-month">{issued.year} 年 {issued.month} 月</span>'
            f'<b class="cal-number">{issued.day}</b><span class="cal-label">日服实装</span></time>'
            f'<div class="cal-grid" aria-hidden="true">{weekdays}{"".join(cells)}</div></div>')


def numbers(c, *, growth_detail=False, free_sweep=False, compact_bonuses=False, itemized=False):
    stats = c["stats"]
    for s in stats:
        colour(s["color"])
    if c["bandId"] == 4:
        return millsage_numbers(c)
    ruled = c["bandId"] in (1, 5)
    peak = max(s["max"] for s in stats)
    if ruled:
        g = c["cultivation"]
        if c["bandId"] == 5:
            free_sweep = free_sweep or compact_bonuses
            # The two operations round at different steps in binary32, per attribute.
            training_rate = c_float(g["trainingRateBp"] / 10000).value
            bonuses = [(int(c_float(s["max"] * training_rate).value),
                        int(c_float(c_float(s["max"] * g["awakeningRateBp"]).value / 10000).value))
                       for s in stats]
            if growth_detail or free_sweep:
                peak = max(s["max"] + sum(pair) for s, pair in zip(stats, bonuses))
            rows = ''.join(ruler_row(s, peak, c["maxLevel"], spray=key,
                                     bonuses=pair if growth_detail or free_sweep else None, free_sweep=free_sweep,
                                     compact_bonuses=compact_bonuses, row_notes=not itemized)
                           for s, key, pair in zip(stats, ("performance", "technique", "visual"), bonuses))
        else:
            rows = ''.join(ruler_row(s, peak, c["maxLevel"]) for s in stats)
        heads = f'<th aria-label="Lv.1"></th><th aria-label="Lv.{c["maxLevel"]}"></th>'
        if c["bandId"] == 5 and free_sweep:
            heads = f'<th scope="col">Lv.1</th><th scope="col">Lv.{c["maxLevel"]}</th>'
        prefix = '<table class="stats ruled"><colgroup><col><col><col></colgroup>'
    else:
        rows = ''.join(f'<tr><th><i class="dot" style="--stat:{s["color"]}"></i>{escape(s["label"])}</th>'
                       f'<td>{s["initial"]:,}</td><td>{s["max"]:,}</td></tr>' for s in stats)
        heads = f'<th>Lv.1</th><th>Lv.{c["maxLevel"]}</th>'
        prefix = '<table class="stats">'
    totals = [sum(s[key] for s in stats) for key in ("initial", "max")]
    table = f'{prefix}<thead><tr><th>等级基础值</th>{heads}</tr></thead><tbody>{rows}</tbody><tfoot><tr><th>综合力</th><td>{totals[0]:,}</td><td class="total">{totals[1]:,}</td></tr></tfoot></table>'
    gains = ''
    if ruled:
        if c["bandId"] == 5:
            training = sum(t for t, a in bonuses)
            awakening = sum(a for t, a in bonuses)
            full = totals[1] + training + awakening
        else:
            training, awakening, full = g["trainingBonus"], g["awakeningBonus"], g["total"]
        counts = (g["trainingStage"]-1, g["awakeningStage"]-1)
        if c["bandId"] == 5 and itemized:
            summary = cultivation_breakdown(stats, bonuses, counts)
        elif c["bandId"] == 5 and compact_bonuses:
            summary = f'<div class="growth-bonuses compact-bonuses">{compact_bonus_items((training, awakening), counts=counts)}</div>'
        else:
            summary = (f'<div class="growth-bonuses"><span>特训 {counts[0]} 次 <b>+{training:,}</b></span>'
                       f'<span>觉醒 {counts[1]} 次 <b>+{awakening:,}</b></span></div>')
        gains = f'<div class="cultivation">{summary}<div class="growth-total"><span>满培养综合力</span><strong>{full:,}</strong></div></div>'
    return '<section class="numbers">' + table + '</section>' + gains


def make(c, *, growth_detail=False, free_sweep=False, compact_bonuses=False, itemized=False, debut_calendar=False,
         caption_pool_ids=True, legacy_calendar_labels=False):
    band, member = c["bandId"], c["characterId"]
    if band not in (1, 2, 3, 4, 5) or member not in range((band-1)*5+1, band*5+1):
        raise ValueError("Unsupported band/member pair")
    if type(c["maxLevel"]) is not int or c["maxLevel"] < 1:
        raise ValueError("Invalid maximum level")
    if [row["label"] for row in c["stats"]] != ["表演", "技巧", "形象"]:
        raise ValueError("Expected performance, technique and visual in display order")
    if band in (2, 3, 4):
        growth = c["cultivation"]
        if growth["maxLevel"] != c["maxLevel"] or [s["key"] for s in growth["stats"]] != ["performance","technique","visual"]:
            raise ValueError("Cultivation data and card header disagree")
        for stat, row in zip(c["stats"], growth["stats"]):
            if (row["initial"],row["base"]) != (stat["initial"],stat["max"]) or row["base"] + row["trainingBonus"] + row["awakeningBonus"] != row["full"]:
                raise ValueError("Base and fully trained stats disagree")
            if band == 3:
                levels = c["levelCurve"][row["key"]]
                if len(levels) != c["maxLevel"] or (levels[0],levels[-1]) != (row["initial"],row["base"]) or any(type(v) is not int for v in levels):
                    raise ValueError("Fader curve does not match the card's level range")
    mew = band == 3
    mygo = band == 1
    millsage = band == 4
    art = ''.join([img("portrait", c["portrait"], c["character"]), img("corner attribute", c["attributeIcon"], c["attributeName"]),
                   img("corner band-emblem", c["emblem"], c["band"]), img("corner rarity", c["rarityIcon"], c["rarityLabel"])])
    frame = media(c["frame"])
    logo = img("band", c["logo"], c["band"])
    traits = f'<span>ID {int(c["id"])}</span><span>{escape(c["category"])}</span>'
    debut = c.get("jpDebutDate")
    if debut and band != 2:
        traits += f'<time class="debut" datetime="{escape(debut)}">实装时间 <span>{escape(debut.replace("-", "."))}</span></time>'
    name = f'<strong>{escape(c["character"])}</strong>'
    identity = f'<div class="member-line">{logo}{name}</div>'
    if band == 5:
        gear = ("吉他", "吉他", "贝斯", "架子鼓", "键盘")[member - 21]
        lineup = (f'<img class="ikka-lineup" src="/ikka/instrument-illustration.svg#member-{member}" '
                  f'alt="一家Dumb Rock! 乐器站位，{escape(c["character"])}的{gear}已高亮">')
        identity = f'<div class="ikka-member-dock">{identity}{lineup}</div>'
    header = f'{identity}<div class="traits">{traits}</div>'
    pattern = '<div class="corner-print" aria-hidden="true"></div>'
    if millsage:
        pattern = ''
        header = (f'<div class="ensemble-heading"><div class="member-line">{logo}{name}</div>'
                  f'<img class="ensemble" src="/millsage/ensemble.svg#{GEAR[member]}" '
                  f'alt="millsage 乐器合奏图，突出显示{escape(c["character"])}的乐器"></div>'
                  f'<div class="traits">{traits}</div>')
    if mygo:
        pattern = f'<svg class="printed-edge" aria-hidden="true" viewBox="70 50 580 1300" preserveAspectRatio="xMidYMid slice"><image href="{media("member_background1.png")}" width="1440" height="1920"/></svg>' + pattern
    footer = '<div class="plate-illustration" aria-hidden="true"></div>'
    corner = '<div class="return-print" aria-hidden="true"></div>'
    if mew:
        pattern = ''
        header = (f'<div class="masthead"><div class="identity"><div class="onair-credit"><span class="tally" lang="en">ON AIR</span>'
                  f'<div class="member-line">{name}</div></div></div><img class="band-shelf" src="/mewtype/band-shelf.svg#{GEAR[member]}" alt="成员设备"></div>'
                  f'<div class="traits">{logo}{traits}</div>')
        footer = '<div class="snack-corner"><img src="/mewtype/left-yokan-still-giant.svg" alt="巨大羊羹"></div>'
        corner = '<div class="host-corner"><img class="maru" src="/mewtype/maru-edge.svg" alt="丸君"></div>'
    articles = []
    facts = []
    for s in c["skills"]:
        duration = gekisou_duration(s.get("sourceTexts")) if s["role"] == "激奏" else None
        if band in (2, 3):
            texts = s["sourceTexts"]
            if len(texts) != 5 or not all(texts):
                raise ValueError("Missing five-level skill text")
            groups = sections(texts)
            facts.append(dict(name=s["name"], groups=groups, texts=texts, duration=duration))
            if mew and duration:
                effects = skill_effects({"clauses": [{"condition": duration["start"] + "：" + duration["effect"],
                                                      "label": "持续时间", "values": duration["values"]}]}, band_id=band)
            else:
                effects = original_effects(dict(groups=groups))
        else:
            if duration:
                # Older gallery inputs place the time window in a clause of its own.
                s = {**s, "clauses": [
                    {**part, "condition": duration["start"], "values": duration["values"]}
                    if part.get("condition") in (duration["mode"] + "持续时间", duration["start"]) else part
                    for part in s.get("clauses", [])
                ]}
            effects = skill_effects(s, s.get("annotation"), band_id=band, language="zh")
        icon = img("skill-icon", s["icon"])
        role = escape(s["role"])
        name_html = f'<h3>{skill_name(s,c["band"])}</h3>'
        kind = f'<span class="kind">{role}</span>'
        if millsage:
            heading = f'<div class="skillhead"><span class="role-label">{icon}</span><div>{kind}{name_html}</div></div>'
        else:
            heading = f'{icon}<div class="skillhead">{kind}{name_html}</div>'
        articles.append(f'<article data-skill-role="{role}">{heading}{effects}</article>')
    links = related(c, event_dates=band == 5 and not debut_calendar, caption_pool_ids=caption_pool_ids,
                    legacy_calendar_labels=legacy_calendar_labels)
    head = ''
    if band == 5 and links:
        if debut_calendar:
            head = debut_calendar_head(debut)
        else:
            events = c["relations"]["events"]
            period = event_window(events[0], legacy_labels=legacy_calendar_labels) if events else ''
            head = f'<div class="calendar-head">{period}</div>'
    right = f'<section class="relation-page">{head}<dl class="relations">{links}</dl>{corner}</section>' if links else ''
    title = title_text(c["title"])
    if millsage:
        title = birthday_title(title)
    header += f'<h1>{title}</h1>'
    if not millsage or c["title"] != c["jpTitle"]:
        header += f'<p class="jp" lang="ja">{escape(c["jpTitle"])}</p>'
    stats_panel = numbers(c, growth_detail=growth_detail, free_sweep=free_sweep, compact_bonuses=compact_bonuses,
                          itemized=itemized)
    if band == 5:
        stats_panel = f'<div class="stat-ledger">{stats_panel}</div>'
    artpage = f'<section class="art-page"><figure><div class="portrait-frame">{art}</div></figure>{stats_panel}{footer}</section>'
    skill_rows = ''.join(articles)
    levels = '<span class="levels-label">Lv.1 → 5</span>'
    skill_panel = f'<h2 class="section">技能 {levels}</h2><section class="skills">{skill_rows}</section>'
    if millsage:
        skill_panel = (f'<h2 class="section" id="skill-heading">技能 {levels}</h2>'
                      '<section class="church-window" aria-labelledby="skill-heading">'
                      '<img class="window-crown" src="/millsage/lancet-head.svg" alt="">'
                      f'<div class="window-glass"><div class="skills">{skill_rows}</div></div></section>')
    if band == 5 and articles:
        skill_panel = f'<div class="ikka-setlist large-skill-icons">{skill_panel}</div>'
    middle = f'<section class="lyric-page">{pattern}<header>{header}</header>{skill_panel}{corner if mew and not right else ""}</section>'
    css = f'--band-color:{colour(c["bandColor"])};--frame:url({frame})'
    if mygo:
        css += f';--corner-art:url(/base/graphics/mygo-ensemble.svg#{GEAR[member]})'
    layout = ' class="foldsheet study-compact"' if mew else ''
    body = f'<main{layout} data-band-id="{band}" style="{css}">{artpage}{middle}{right}</main>'
    if mew:
        body = f'<div id="print"><div class="sheet-shadow">{body}</div></div>'
        styles = ["mewtype/sheet.css","mewtype/print.css", *["mewtype/paper/"+n+".css" for n in ("mewtype","feed","folds","creases")]]
    else:
        styles = ["base/sheet.css"]
        if band != 5:
            styles.append("base/paper/mygo-ave.css")
        styles.append("base/print.css")
        if band == 5:
            styles.extend(("ikka/sleeve.css", "ikka/growth-spray.css", "ikka/instruments.css",
                           "ikka/setlist.css", "ikka/setlist-pencil.css", "ikka/setlist-ink.css", "ikka/calendar.css",
                           "ikka/ledger.css", "ikka/rehearsal-notes.css", "ikka/compact-calendar.css"))
            if not (debut_calendar or legacy_calendar_labels):
                styles.extend(("ikka/calendar-type.css", "ikka/calendar-values.css", "ikka/series-type.css"))
        if mygo:
            if right:
                styles.append("base/paper/mygo-foldout.css")
            styles.append("base/paper/mygo-score.css")
            if right:
                styles.append("base/paper/mygo-clippings.css")
        if millsage:
            styles.append("millsage/sleeve.css")
    styles.insert(0, "fonts.css")
    stylesheets = ''.join(f'<link rel="stylesheet" href="/{file}">' for file in styles)
    script = "mewtype" if mew else "base"
    html = f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">{stylesheets}</head><body>{body}<script src="/{script}/fit-folds.js"></script></body></html>'
    return dict(html=html, articles=facts)


if __name__ == "__main__":
    print(json.dumps(make(json.loads(Path(sys.argv[1]).read_bytes()), growth_detail="--growth-detail" in sys.argv[2:],
                          free_sweep="--free-sweep" in sys.argv[2:], compact_bonuses="--simple-sweep" in sys.argv[2:],
                          itemized="--bonus-breakdown" in sys.argv[2:], debut_calendar="--debut-calendar" in sys.argv[2:],
                          caption_pool_ids="--legacy-pool-ids" not in sys.argv[2:],
                          legacy_calendar_labels="--legacy-calendar-labels" in sys.argv[2:])))
