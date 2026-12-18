'use strict'
// The model already contains the measured AP buckets, ties and elapsed times.
// Work only with the requested sheet. No client-side ranking or recapture.
function drawArenaPanel(d, main) {
  const logo = band => '<img src="' + safe(d.logoPrefix) + band + '.png" alt="">'
  const header = '<div class="av-head"><div class="av-title">' +
    (d.band ? logo(d.band) : '') + '<strong>' + safe(d.title) + '</strong>' +
    '<span>第 ' + d.season + ' 赛季</span><div>' + safe(d.region) + '　' + safe(d.zone) +
    '</div></div>' + (d.times.length ? '<div class="av-times">' +
      d.times.map(([label, value]) => '<span>' + safe(label) + '<b>' + safe(value) + '</b></span>').join('') +
      '</div>' : '') + '</div>'

  function position(tier, rank) {
    const tied = rank != null && rank !== tier
    const badge = !tied && rank >= 1 && rank <= 3
    return '<div class="av-position">' + (badge ? rankSymbol(rank) : '<span class="av-tier av-fit">T' + tier + '</span>') +
      (tied ? '<span>并列 ' + rank + '</span>' : '') + '</div>'
  }

  function text(item, key) {
    return '<span class="' + key + ' av-fit" style="color:' + item.color + '">' + safe(item.text) + '</span>'
  }

  function meter(cell) {
    if (!cell.meter || !cell.meter.some(Boolean)) return ''
    const bars = cell.meter.map((bin, index) => {
      if (!bin) return ''
      const [y, height, color] = bin
      return '<rect x="' + (index * 22 + 1) + '" y="' + y + '" width="17" height="' + height +
        '" rx="3" fill="' + (color || 'currentColor') + '"/>'
    }).join('')
    return '<svg class="av-meter" viewBox="0 0 261 58">' + bars + '</svg>'
  }

  function overview() {
    const columns = '<div class="av-band-row av-bands"><div>档位</div>' +
      d.colors.map((tone, i) => '<div class="av-logo" style="--tone:' + tone + '">' + logo(i + 1) +
        '</div>').join('') + '</div>'
    return d.rows.map((row, i) => {
      const values = row.cells.map((cell, j) =>
        '<div class="av-score" style="color:' + d.colors[j] + '">' +
        text(cell, 'av-ap') + (row.change ? '<div class="av-change">' +
        (cell.change ? text(cell.change, 'av-net') : '') + '</div>' : '') +
        (row.meter ? '<div class="av-bars">' + meter(cell) + '</div>' : '') + '</div>').join('')
      return (i % 20 === 0 ? columns : '') +
        '<div class="av-band-row av-data' + shade(row, i) + '" style="height:' + row.height +
        'px">' + position(row.position, row.position) + values + '</div>'
    }).join('')
  }

  function shade(row, index) {
    if (row.position === d.target && d.target != null) return ' av-current'
    return index % 2 ? ' av-odd' : ''
  }

  function table() {
    const titles = d.columns.map(([label]) => '<div>' + safe(label) + '</div>').join('')
    const widths = d.columns.map(([, width]) => width + 'px').join(' ')
    const rows = d.rows.map((row, i) => {
      const cells = row.cells.map((cell, j) => {
        if (d.panel === 'race' && !j) return position(row.position, row.rank)
        if (row.player && j === 1) {
          return '<div class="av-player">' + playerFace(row) + '<div><span dir="auto">' +
            safe(cell.text) + '</span>' + (row.new ? '<b>新进前十</b>' : '') + '</div></div>'
        }
        return '<div>' + text(cell, 'av-number') + '</div>'
      }).join('')
      return '<div class="av-grid av-data' + shade(row, i) + '">' + cells + '</div>'
    }).join('')
    return '<div class="av-table' + (d.rows[0].player ? ' av-names' : '') +
      '" style="--widths:' + widths + ';--height:' + d.rowHeight +
      'px"><div class="av-grid av-labels">' + titles + '</div>' + rows + '</div>'
  }

  function plot(p) {
    if (!p) return ''
    const legend = p.lines.map(s => '<span style="color:' + s.color + '">' + safe(s.name) + '</span>').join('')
    const y = p.y.map(([py, label]) => '<path d="M188 ' + py + 'H1560"/><text x="167" y="' +
      (py + 12) + '" text-anchor="end">' + safe(label) + '</text>').join('')
    const x = p.x.map(([px, label]) => '<text x="' + px + '" y="554" text-anchor="middle">' +
      safe(label) + '</text>').join('')
    const lines = p.lines.map(s => {
      const [px, py] = s.points[s.points.length - 1]
      const parts = s.segments.map(([start, stop]) => {
        const points = s.points.slice(start, stop)
        if (points.length === 1) {
          return '<circle cx="' + points[0][0] + '" cy="' + points[0][1] + '" r="6" fill="' + s.color + '"/>'
        }
        return '<polyline fill="none" stroke="' + s.color + '" stroke-width="6" stroke-linejoin="round" points="' +
          points.map(pt => pt.join(',')).join(' ') + '"/>'
      }).join('')
      return parts + '<circle cx="' + px + '" cy="' + py +
        '" r="12" fill="' + s.color + '" stroke="#1c1b33" stroke-width="4"/>'
    }).join('')
    return '<div class="av-keys"><strong>开季后 AP</strong>' + legend + '</div>' +
      '<svg class="av-plot" viewBox="0 77 1680 494">' + y + x + lines + '</svg>'
  }

  main.parentElement.classList.add('av-canvas')
  main.className = 'av-sheet av-' + d.panel
  main.innerHTML = header + (d.panel === 'five' ? overview() : table() + plot(d.plot))
  // AP digit counts and names vary. Measure after loading the same fonts used by the sheet.
  const shrink = []
  for (const el of main.querySelectorAll('.av-fit')) {
    if (el.scrollWidth > el.clientWidth && el.clientWidth) {
      const px = parseFloat(getComputedStyle(el).fontSize)
      shrink.push([el, Math.floor(px * (el.clientWidth - 1) / el.scrollWidth)])
    }
  }
  for (const [el, size] of shrink) el.style.fontSize = size + 'px'
}
