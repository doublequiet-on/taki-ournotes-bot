from html import escape

def free_sweep_svg(spray, split, end, units, bonuses):
    training, awakening = bonuses
    trained = end + units * training
    # Each body meets its overprint at its own drawn tip; only x encodes value.
    tip = {"performance": 6.1, "technique": 13.2, "visual": 14.8}[spray] + 2
    asset = "/member-detail/ikka/free-sweep.svg"
    mask = f"pickup-{spray}"
    tails = []
    if training:
        tails.append(f'<use href="{asset}#overprint" transform="translate({end:.5f} {tip}) scale({units*training/100:.7f} .72)"/>')
    if awakening:
        launch_y = tip - 3.7 * .72 if training else tip
        tails.append(f'<use href="{asset}#flick" transform="translate({trained:.5f} {launch_y:.3f}) scale({units*awakening/100:.7f} .72)"/>')
    # A hairline continues from the last painted drop into the maximum-value
    # column. The coloured body and both bonus segments retain the shared scale.
    last_x = trained + units * awakening
    last_y = tip - .72 * ((3.7 if training else 0) + (6.2 if awakening else 0))
    run = 211 - last_x
    return f'''<svg class="spray-range" viewBox="0 0 213 30" preserveAspectRatio="none" aria-hidden="true">
      <defs><mask id="{mask}" maskUnits="userSpaceOnUse" x="0" y="-1" width="101" height="32">
        <rect y="-1" width="101" height="32" fill="white"/>
        <rect y="-1" width="{split:.5f}" height="32" fill="#909090"/>
      </mask></defs>
      <path class="column-guide" display="none" fill="currentColor" d="M{last_x:.4f} {last_y:.3f}
        q{run*.42:.4f} -.8 {run:.4f} -.35 l{-min(9, run*.25):.4f} 1.65
        Q{last_x+run*.44:.4f} {last_y+1.8:.3f} {last_x:.4f} {last_y+2.5:.3f}Z"/>
      <g transform="translate(0 2) scale({end/100:.7f} 1)" mask="url(#{mask})"><use href="{asset}#{spray}"/></g>
      <g class="boost-ink">{''.join(tails)}</g></svg>'''


def bonus_notes(bonuses):
    training, awakening = bonuses
    return (f'<div class="growth-notes"><span class="training-note">特训 <b>+{training:,}</b></span>'
            f'<span class="awakening-note">觉醒 <b>+{awakening:,}</b></span></div>')


def compact_bonus_items(bonuses, *, counts=None):
    training, awakening = bonuses
    labels = ("特训", "觉醒")
    if counts is not None:
        labels = tuple(f"{label} {count} 次" for label, count in zip(labels, counts))
    if training == awakening:
        pause = "，" if counts is not None else ""
        return f'<span>{labels[0]}、{labels[1]}{pause}各 <b>+{training:,}</b></span>'
    return ''.join(f'<span>{label} <b>+{value:,}</b></span>' for label, value in zip(labels, bonuses))


def cultivation_breakdown(stats, bonuses, counts):
    training, awakening = zip(*bonuses)
    labels = (f"特训 {counts[0]} 次", f"觉醒 {counts[1]} 次")
    if training == awakening:
        entries = [(f"{labels[0]}、{labels[1]}", "各", training)]
    else:
        entries = [(label, "合计", values) for label, values in zip(labels, (training, awakening))]
    headers = ''.join(f'<th scope="col" style="--stat:{s["color"]}">{escape(s["label"])}</th>' for s in stats)
    tables = []
    for caption, qualifier, values in entries:
        amounts = ''.join(f'<td>+{amount:,}</td>' for amount in values)
        total = f'<span class="entry-total">{qualifier} <b>+{sum(values):,}</b></span>'
        tables.append(f'<table class="bonus-entry"><caption><span class="entry-heading"><span>{caption}</span>'
                      f'{total}</span></caption><thead><tr>{headers}</tr></thead><tbody><tr>{amounts}</tr></tbody></table>')
    return '<div class="bonus-breakdown">' + ''.join(tables) + '</div>'


def ruler_row(stat, peak, max_level, *, spray=None, bonuses=None, free_sweep=False, compact_bonuses=False, row_notes=True):
    if spray:
        # This horizontal scale is shared by all three attributes on the card.
        zero = 0
        # Leave room for the last level label to sit under the landing mark.
        units = (195 - zero) / max(1, peak)
        start = zero + units * stat["initial"]
        end = zero + units * stat["max"]
    else:
        # The MyGO ruler shares its zero and maximum across the three rows.
        start = 3 + 207 * stat["initial"] / peak
        end = 3 + 207 * stat["max"] / peak
    labels = (f'<div class="axis-levels" style="--first:{100*start/213:.3f}%;--last:{100*end/213:.3f}%">'
              f'<span>Lv.1</span><span>Lv.{max_level}</span></div>')
    reading = f'''<tr class="reading"><th scope="row" style="--stat:{stat["color"]}">{escape(stat["label"])}</th><td>{stat["initial"]:,}</td><td>{stat["max"]:,}</td></tr>'''
    if spray:
        split = 100 * stat["initial"] / max(1, stat["max"])
        if free_sweep:
            paint = free_sweep_svg(spray, split, end, units, bonuses)
            notes = ''
            if row_notes:
                notes = (f'<div class="growth-notes compact-bonuses">{compact_bonus_items(bonuses)}</div>'
                         if compact_bonuses else bonus_notes(bonuses))
            return reading + f'''<tr class="rail"><td colspan="3" style="--stat:{stat["color"]}">
              <div class="growth-strip row-sweep free-sweep">{paint}{notes}</div></td></tr>'''
        # The stroke leaves the foot of the label at y=-4 and lands at y=7.5.
        tick_y = -4 + 11.5 * split / 100
        mask = f"level-ink-{spray}"
        extension = notes = ""
        if bonuses is not None:
            training, awakening = bonuses
            trained = end + units * training
            full = trained + units * awakening
            if training:
                extension += f'<path class="training-segment" d="M{end:.3f} 7.5 H{trained:.3f}"/>'
            if awakening:
                extension += f'<path class="awakening-segment" d="M{trained:.3f} 7.5 H{full:.3f}"/>'
            if training or awakening:
                extension += f'<path class="full-mark" d="M{full:.3f} 5 l2.5 2.5 -2.5 2.5 -2.5 -2.5Z"/>'
            if row_notes:
                notes = bonus_notes(bonuses)
        return reading + f'''<tr class="rail"><td colspan="3" style="--stat:{stat["color"]}">
          <div class="growth-strip row-sweep">
          <svg class="spray-range" viewBox="0 0 213 24" preserveAspectRatio="none" aria-hidden="true">
            <defs><mask id="{mask}" maskUnits="userSpaceOnUse" x="0" y="-2" width="101" height="28">
              <rect width="101" height="24" fill="white"/>
              <rect width="{split:.4f}" height="24" fill="#b2b2b2"/>
            </mask></defs>
            <g transform="translate({zero} 0) scale({(end-zero)/100:.6f} 1)">
              <g transform="matrix(1 .2 0 1 0 -20)" mask="url(#{mask})">
                <path fill="currentColor" fill-rule="evenodd" d="M0 15.2L3.1 13.8 1.5 15.1Q8 13.4 15 12.8L12.5 14.1Q21 12.8 29 12.4L24 13.8Q32 12.9 43 12.1Q35 14.2 26 14.8L29 15.4Q17 16.8 10 17.5L12 16.3Q5.2 18 0 18.3Z M5.6 15.6L11.2 14.8 7.3 15.8Z M16.3 14.9L22 14.1 17.8 15.1Z"/>
                <use href="/member-detail/ikka/growth-spray.svg#{spray}"/>
              </g>
            </g>
            <path class="takeoff" d="M{start-0.75:.3f} {tick_y+3.5:.2f} l1.5 -7"/>
            {extension}
            <circle class="landing" cx="{end:.3f}" cy="{7.5 if stat["max"] else -4}" r="2.65"/>
          </svg>{labels}{notes}</div></td></tr>'''
    middle = (start + end) / 2
    return reading + f'''
      <tr class="rail" aria-hidden="true"><td colspan="3" style="--ink:color-mix(in srgb,{stat["color"]} 72%,#334e5c)">
        <svg viewBox="0 0 213 10" preserveAspectRatio="none">
          <path fill="var(--ink)" d="M{start:.2f} 6.4Q{middle:.2f} 5.7 {end:.2f} 5.9L{end:.2f} 8.2Q{middle:.2f} 7.8 {start:.2f} 7.5Z"/>
          <path class="ink" d="m{start-0.65:.2f} 9.4 1.3-4.8" stroke-width="1.65" stroke-linecap="round"/>
          <circle class="tip" cx="{end:.2f}" cy="7" r="2.2"/>
        </svg>{labels}</td></tr>'''
