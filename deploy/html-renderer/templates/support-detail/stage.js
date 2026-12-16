const stage = (() => {
'use strict';

const BANDS = {
  2: {
    id: 2,
    slug: 'ave-mujica',
    name: 'Ave Mujica',
    wordmark: 'wordmark-2.png',
    emblem: 'band-2-emblem.png',
    requiredFonts: ['Ave Incised', 'Ave Serif SC', 'Ave Mincho', 'Roboto Variable', 'Noto Sans SC Variable'],
  },
  4: {
    id: 4,
    slug: 'millsage',
    name: 'millsage',
    wordmark: 'wordmark-4.png',
    emblem: 'band-4-emblem.png',
    requiredFonts: ['Millsage Serif', 'Roboto Variable', 'Noto Sans SC Variable'],
  },
  5: {
    id: 5,
    slug: 'ikka',
    name: '一家Dumb Rock!',
    wordmark: 'wordmark-5.png',
    emblem: 'band-5-emblem.png',
    requiredFonts: ['IkkaDisplay', 'IkkaSection', 'IkkaKai', 'Roboto Variable', 'Noto Sans SC Variable'],
  },
};

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => (
    {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]
  ));
}

function splitSkillName(rawName) {
  const name = String(rawName || '').trim();
  if (!name) return {main: '', suffix: ''};
  // Only split trailing parenthetical suffix when a main title precedes it (supports both fullwidth and ASCII parens).
  const fullIdx = name.indexOf('（');
  const asciiIdx = name.indexOf('(');
  const idx = fullIdx > 0 && asciiIdx > 0
    ? Math.min(fullIdx, asciiIdx)
    : fullIdx > 0
      ? fullIdx
      : asciiIdx > 0
        ? asciiIdx
        : -1;
  if (idx <= 0) return {main: name, suffix: ''};
  return {main: name.slice(0, idx).trimEnd(), suffix: name.slice(idx)};
}

function highlightClause(rawText) {
  const escaped = escapeHtml(rawText);
  // Keep compact parenthetical caps & LIFE/上限 numeric pairs unbroken across line wraps.
  const pattern = /(若为「[^」]+」成员|[（(](?:最多|最高|上限)\s*\d+(?:\.\d+)?(?:%|次|秒|pt)?[）)]|(?:LIFE回复|LIFE|上限)\s*\d+(?:\.\d+)?(?:%|次|秒|pt)?|(?:COMBO|JUST|LUCK)激奏期间|(?<![A-Za-z])(?:SUPER LUCKY|NO LUCK|LUCKY|PERFECT|GREAT|GOOD|BAD|MISS)(?![A-Za-z])|[+-]?\d+(?:\.\d+)?(?:%|次|秒|pt))/g;
  return escaped.replace(pattern, match => {
    if (match.startsWith('若为「')) {
      return `<em class="cond-tag">${match}</em>`;
    }
    if (/^[（(](?:最多|最高|上限)/.test(match)) {
      const inner = match.replace(/(\d+(?:\.\d+)?(?:%|次|秒|pt)?)/, '<b>$1</b>');
      return `<span class="keep-phrase">${inner}</span>`;
    }
    const prefixed = /^(LIFE回复|LIFE|上限)(\s*)(\d+(?:\.\d+)?(?:%|次|秒|pt)?)$/.exec(match);
    if (prefixed) {
      return `<span class="keep-phrase">${prefixed[1]}${prefixed[2]}<b>${prefixed[3]}</b></span>`;
    }
    return `<b>${match}</b>`;
  });
}

function hasUnclosedParen(prefix) {
  let depth = 0;
  for (const ch of prefix) {
    if (ch === '（' || ch === '(') depth++;
    else if ((ch === '）' || ch === ')') && depth > 0) depth--;
  }
  return depth > 0;
}

function parseDescription(rawDescription) {
  const text = String(rawDescription || '').trim();
  if (!text) return [];
  const rawLines = text.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  const blocks = [];
  let inCond = false;

  for (const line of rawLines) {
    // Explicit common footnotes reset out of the member-specific bonus callout.
    if (/^(?:※|注[：:])/.test(line)) {
      inCond = false;
      blocks.push({cond: false, lines: [line]});
      continue;
    }
    // Only split inline "若为「...」成员" when not wrapped inside an unclosed opening parenthesis (tracks nesting depth).
    const condMatch = /^(.*?)((?:若为「[^」]+」成员).*)$/.exec(line);
    if (condMatch && condMatch[1].trim() && !hasUnclosedParen(condMatch[1])) {
      blocks.push({cond: false, lines: [condMatch[1].trim()]});
      inCond = true;
      blocks.push({cond: true, lines: [condMatch[2].trim()]});
      continue;
    }
    if (line.startsWith('若为「')) {
      inCond = true;
      blocks.push({cond: true, lines: [line]});
    } else if (inCond) {
      blocks[blocks.length - 1].lines.push(line);
    } else {
      if (!blocks.length || blocks[blocks.length - 1].cond) {
        blocks.push({cond: false, lines: [line]});
      } else {
        blocks[blocks.length - 1].lines.push(line);
      }
    }
  }
  return blocks;
}

function parseDateSpan(rawDates) {
  const text = String(rawDates || '').trim();
  if (!text) return null;
  const m = /(\d{4})\.(\d{1,2})\.(\d{1,2})(?:\s+\d{1,2}:\d{2})?\s*[–—~-]\s*(?:(\d{4})\.)?(\d{1,2})\.(\d{1,2})(?:\s+\d{1,2}:\d{2})?/.exec(text);
  if (!m) return {raw: text, year: '', range: text};
  const [, y1, m1, d1, y2, m2, d2] = m;
  const endPart = y2 && y2 !== y1 ? `${y2}.${m2}.${d2}` : `${m2}.${d2}`;
  return {
    raw: text,
    year: `${y1} 年`,
    start: `${m1}.${d1}`,
    end: endPart,
    range: `${m1}.${d1} – ${endPart}`,
  };
}

function normalizeSkill(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const rows = Array.isArray(raw.rows)
    ? raw.rows
        .filter(r => r && typeof r === 'object')
        .map(row => ({
          label: String(row.label ?? '').trim(),
          values: Array.isArray(row.values) ? row.values.map(v => String(v ?? '').trim() || '—') : [],
        }))
        .filter(row => row.label || row.values.length)
    : [];
  const colCount = Math.max(0, ...rows.map(r => r.values.length));
  const paddedRows = rows.map(r => ({
    label: r.label,
    values: Array.from({length: colCount}, (_, i) => r.values[i] ?? '—'),
  }));
  const levelHeads = Array.from({length: colCount}, (_, i) => `Lv.${i + 1}`);
  const {main, suffix} = splitSkillName(raw.name);
  const description = String(raw.description || '').trim();
  if (!main && !suffix && !description && !paddedRows.length) return null;
  return {
    role: String(raw.role || '').trim(),
    skillId: raw.skillId,
    name: String(raw.name || '').trim(),
    nameMain: main,
    nameSuffix: suffix,
    icon: String(raw.icon || '').trim(),
    unit: String(raw.unit || '').trim(),
    description,
    blocks: parseDescription(description),
    rows: paddedRows,
    colCount,
    levelHeads,
  };
}

function normalizeEvent(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const targets = Array.isArray(raw.targets)
    ? raw.targets
        .filter(g => g && Array.isArray(g.icons))
        .map(g => ({
          label: String(g.label || '').trim(),
          icons: g.icons
            .filter(ic => ic && String(ic.image || '').trim())
            .map(ic => ({name: String(ic.name || '').trim(), image: String(ic.image).trim()})),
        }))
        .filter(g => g.icons.length > 0)
    : [];
  const bonuses = Array.isArray(raw.bonuses)
    ? raw.bonuses
        .filter(r => Array.isArray(r) && r.length > 1)
        .map(r => r.map(v => String(v ?? '').trim() || '—'))
    : [];
  const id = raw.id !== undefined && raw.id !== null ? String(raw.id).trim() : '';
  const name = String(raw.name || '').trim();
  const banner = String(raw.banner || '').trim();
  const rawDates = String(raw.dates || raw.period || '').trim();
  const scope = String(raw.scope || '').trim();
  if (!id && !name && !banner && !bonuses.length) return null;
  return {
    id,
    name,
    dates: rawDates,
    dateSpan: parseDateSpan(rawDates),
    banner,
    targets,
    scope,
    bonuses,
  };
}

function normalizeGachas(rawList) {
  if (!Array.isArray(rawList)) return [];
  const byIdIdx = new Map();
  const byNameIdx = new Map();
  const out = [];

  const enrich = (idx, entry) => {
    const prev = out[idx];
    if (!prev.id && entry.id) {
      prev.id = entry.id;
      byIdIdx.set(entry.id, idx);
    }
    if (!prev.name && entry.name) {
      prev.name = entry.name;
      if (!byNameIdx.has(entry.name)) byNameIdx.set(entry.name, idx);
    }
    if (!prev.banner && entry.banner) prev.banner = entry.banner;
    if (!prev.role && entry.role) prev.role = entry.role;
  };

  for (const item of rawList) {
    if (!item || typeof item !== 'object') continue;
    const id = item.id !== undefined && item.id !== null ? String(item.id).trim() : '';
    const name = String(item.name || '').trim();
    const banner = String(item.banner || '').trim();
    const role = String(item.role || '').trim();
    if (!id && !name && !banner) continue;

    if (id && byIdIdx.has(id)) {
      enrich(byIdIdx.get(id), {id, name, banner, role});
      continue;
    }
    if (name && byNameIdx.has(name)) {
      const prevIdx = byNameIdx.get(name);
      const prev = out[prevIdx];
      // Merge when either entry lacks an ID or both share the same ID; distinct non-empty IDs remain distinct pools.
      if (!prev.id || !id || prev.id === id) {
        enrich(prevIdx, {id, name, banner, role});
        continue;
      }
    }

    const nextIdx = out.length;
    if (id) byIdIdx.set(id, nextIdx);
    if (name && !byNameIdx.has(name)) byNameIdx.set(name, nextIdx);
    out.push({id, name, banner, role});
  }
  return out;
}

function normalizeCard(raw) {
  if (!raw || typeof raw !== 'object') throw new Error('Support card JSON must be an object.');
  const band = BANDS[raw.bandId];
  if (!band) {
    throw new Error(`Unsupported bandId ${raw.bandId}. Expected one of: ${Object.keys(BANDS).join(', ')}`);
  }
  const members = Array.isArray(raw.members)
    ? raw.members.map(m => String(m || '').trim()).filter(Boolean)
    : [];
  const stats = Array.isArray(raw.stats)
    ? raw.stats
        .filter(r => Array.isArray(r) && r.length >= 2)
        .map(r => [
          String(r[0] ?? '').trim() || '—',
          String(r[1] ?? '').trim() || '—',
          String(r[2] ?? '').trim() || '—',
          String(r[3] ?? '').trim() || '—',
        ])
    : [];
  const cleanedRanks = Array.isArray(raw.ranks)
    ? raw.ranks.map(v => String(v ?? '').trim()).filter(Boolean)
    : [];
  const rawRanks = cleanedRanks.length ? cleanedRanks : ['1', '2', '3', '4', '5'];
  const rawGrowth = Array.isArray(raw.growth)
    ? raw.growth.filter(r => Array.isArray(r) && r.length >= 2)
    : [];
  const rankCount = Math.max(rawRanks.length, ...rawGrowth.map(r => r.length - 1));
  const ranks = Array.from({length: rankCount}, (_, i) => rawRanks[i] ?? String(i + 1));
  const growth = rawGrowth.map(r => [
    String(r[0] ?? '').trim() || '—',
    ...Array.from({length: rankCount}, (_, i) => String(r[i + 1] ?? '').trim() || '—'),
  ]);
  const skills = Array.isArray(raw.skills) ? raw.skills.map(normalizeSkill).filter(Boolean) : [];
  const events = Array.isArray(raw.events) ? raw.events.map(normalizeEvent).filter(Boolean) : [];
  const gachas = normalizeGachas(raw.gachas);
  const category = String(raw.category || '').trim();
  const id = raw.id !== undefined && raw.id !== null ? String(raw.id).trim() : '';

  return {
    id,
    bandId: band.id,
    band,
    wordmark: String(raw.wordmark || band.wordmark).trim(),
    emblem: String(raw.emblem || band.emblem).trim(),
    art: String(raw.art || '').trim(),
    frame: String(raw.frame).trim(),
    rarityImage: String(raw.rarityImage).trim(),
    rarityName: String(raw.rarityName).trim(),
    members,
    title: String(raw.title || '').trim(),
    originalTitle: String(raw.originalTitle || '').trim(),
    category,
    isLimited: category === '限定',
    startDate: String(raw.startDate || '').trim(),
    attribute: raw.attribute && String(raw.attribute.image || '').trim()
      ? {name: String(raw.attribute.name || '').trim(), image: String(raw.attribute.image).trim()}
      : null,
    stats,
    ranks,
    growth,
    skills,
    events,
    gachas,
    hasRelations: events.length > 0 || gachas.length > 0,
  };
}

const img = (name, cls, alt = '') =>
  name ? `<img class="${cls}" src="${asset(name)}" alt="${escapeHtml(alt)}">` : '';

function formatMembers(members) {
  if (!members.length) return '';
  return members.map((member, index) => {
    const sep = index < members.length - 1 ? '<span class="member-sep">、</span>' : '';
    const slash = member.indexOf(' / ');
    if (slash > 0) {
      const alias = escapeHtml(member.slice(0, slash));
      const real = escapeHtml(member.slice(slash + 3));
      return `<span class="member-item has-alias"><span class="member-alias">${alias}</span><span class="member-slash">/</span><span class="member-real">${real}</span>${sep}</span>`;
    }
    return `<span class="member-item"><span class="member-real">${escapeHtml(member)}</span>${sep}</span>`;
  }).join('');
}

function renderStatsTable(stats) {
  if (!stats.length) return '';
  const body = stats.map(([level, ...vals], idx) => {
    const isMax = idx === stats.length - 1 && stats.length > 1;
    const cols = vals.map((v, ci) => `<td class="stat-col-${ci}">${escapeHtml(v)}</td>`).join('');
    return `<tr class="${isMax ? 'is-max-row' : ''}"><th scope="row">${escapeHtml(level)}</th>${cols}</tr>`;
  }).join('');
  return `<section class="base-block">
    <h2>等级基础值</h2>
    <table class="stats-table">
      <colgroup><col class="col-label"><col class="col-stat"><col class="col-stat"><col class="col-stat"></colgroup>
      <thead><tr><th>等级</th><th class="stat-col-0">表演</th><th class="stat-col-1">技巧</th><th class="stat-col-2">形象</th></tr></thead>
      <tbody>${body}</tbody>
    </table>
  </section>`;
}

function renderGrowthTable(ranks, growth) {
  if (!growth.length) return '';
  const colgroup = `<colgroup><col class="col-label">${ranks.map(() => '<col class="col-rank">').join('')}</colgroup>`;
  const headCells = ranks.map((r, i) =>
    `<th${i === ranks.length - 1 ? ' class="is-max"' : ''}>${escapeHtml(r)}</th>`
  ).join('');
  const rows = growth.map(([label, ...vals]) => {
    const cells = vals.map((v, i) =>
      `<td${i === vals.length - 1 ? ' class="is-max"' : ''}>${escapeHtml(v)}</td>`
    ).join('');
    return `<tr><th scope="row">${escapeHtml(label)}</th>${cells}</tr>`;
  }).join('');
  return `<section class="growth-block">
    <h2>留影培养</h2>
    <table class="rank-table growth-table" style="--rank-cols:${ranks.length}">
      ${colgroup}
      <thead><tr><th>留影 Rank</th>${headCells}</tr></thead>
      <tbody>${rows}</tbody>
    </table>
  </section>`;
}

function estimateTierLabelWidth(skills) {
  let maxEst = 0;
  let maxCols = 0;
  for (const s of skills) {
    if (s.colCount > maxCols) maxCols = s.colCount;
    const texts = [s.unit, ...s.rows.map(r => r.label)].filter(Boolean);
    for (const t of texts) {
      let w = 0;
      for (const ch of t) w += /[\x00-\x7f]/.test(ch) ? 8.6 : 14.5;
      if (w > maxEst) maxEst = w;
    }
  }
  const cap = maxCols >= 6 ? 114 : 148;
  return Math.max(82, Math.min(cap, Math.ceil(maxEst + 14)));
}

function renderSkillArticle(skill, bandId) {
  const iconHtml = bandId === 4
    ? `<span class="role-medallion">${img(skill.icon, 'skill-icon', skill.role)}</span>`
    : img(skill.icon, 'skill-icon', skill.role);
  const titleHtml = skill.nameSuffix
    ? `${escapeHtml(skill.nameMain)}<span class="skill-suffix">${escapeHtml(skill.nameSuffix)}</span>`
    : escapeHtml(skill.nameMain);

  const copyHtml = skill.blocks.map(block => {
    const lines = block.lines.map(line => `<span class="copy-line">${highlightClause(line)}</span>`).join('');
    return `<div class="${block.cond ? 'member-cond' : 'base-copy'}">${lines}</div>`;
  }).join('');

  let tableHtml = '';
  if (skill.rows.length && skill.colCount > 0) {
    const colgroup = `<colgroup><col class="col-tier-label">${skill.levelHeads.map((_, i) =>
      `<col class="col-tier-val${i === skill.colCount - 1 ? ' is-max' : ''}">`
    ).join('')}</colgroup>`;
    const heads = skill.levelHeads.map((h, i) =>
      `<th${i === skill.colCount - 1 ? ' class="is-max"' : ''}>${escapeHtml(h)}</th>`
    ).join('');
    const body = skill.rows.map(row => {
      const cells = row.values.map((val, i) => {
        const isMax = i === skill.colCount - 1;
        return `<td${isMax ? ' class="is-max"' : ''}><span>${escapeHtml(val)}</span></td>`;
      }).join('');
      return `<tr><th scope="row">${escapeHtml(row.label)}</th>${cells}</tr>`;
    }).join('');
    tableHtml = `<table class="tier-table${skill.rows.length > 1 ? ' is-multi-row' : ''}" data-tier-cols="${skill.colCount}" style="--tier-cols:${skill.colCount}">
      ${colgroup}
      <thead><tr><th class="unit-head">${escapeHtml(skill.unit)}</th>${heads}</tr></thead>
      <tbody>${body}</tbody>
    </table>`;
  }

  return `<article class="skill-card" data-role="${escapeHtml(skill.role)}">
    <div class="skill-head">
      ${iconHtml}
      <div class="skill-title-wrap">
        ${skill.role ? `<span class="skill-role">${escapeHtml(skill.role)}</span>` : ''}
        ${titleHtml ? `<h3>${titleHtml}</h3>` : ''}
      </div>
      ${skillId(skill.skillId)}
    </div>
    ${copyHtml ? `<div class="skill-copy">${copyHtml}</div>` : ''}
    ${tableHtml}
  </article>`;
}

function renderEventTargets(targets) {
  if (!targets.length) return '';
  return `<div class="event-targets">${targets.map(group =>
    `<span class="target-group"><span class="target-label">${escapeHtml(group.label)}</span>${
      group.icons.map(ic => img(ic.image, 'target-icon', ic.name)).join('')
    }</span>`
  ).join('')}</div>`;
}

function renderEventBonusTable(event, ranks) {
  if (!event.bonuses.length) return '';
  const rankCount = Math.max(ranks.length, ...event.bonuses.map(r => r.length - 1));
  const usedRanks = Array.from({length: rankCount}, (_, i) => ranks[i] ?? String(i + 1));
  const colgroup = `<colgroup><col class="col-label">${usedRanks.map(() => '<col class="col-rank">').join('')}</colgroup>`;
  const headCols = usedRanks.map((r, i) =>
    `<th${i === usedRanks.length - 1 ? ' class="is-max"' : ''}>${escapeHtml(r)}</th>`
  ).join('');
  const rows = event.bonuses.map(([label, ...vals], idx) => {
    const cells = Array.from({length: rankCount}, (_, i) =>
      `<td${i === rankCount - 1 ? ' class="is-max"' : ''}>${escapeHtml(vals[i] ?? '—')}</td>`
    ).join('');
    return `<tr class="${idx === 0 ? 'bonus-total' : 'bonus-sub'}"><th scope="row">${escapeHtml(label)}</th>${cells}</tr>`;
  }).join('');
  return `<div class="bonus-wrap">
    ${event.scope ? `<p class="event-scope">${escapeHtml(event.scope)}</p>` : ''}
    <table class="rank-table bonus-table" data-rank-cols="${rankCount}" style="--rank-cols:${rankCount}">
      ${colgroup}
      <thead><tr><th>留影 Rank</th>${headCols}</tr></thead>
      <tbody>${rows}</tbody>
    </table>
  </div>`;
}

function renderEventEntry(event, card, showInlineDate = true) {
  const hasBanner = Boolean(event.banner);
  const bannerHtml = hasBanner ? `<div class="event-banner-wrap">${img(event.banner, 'event-banner', event.name)}</div>` : '';
  const idHtml = event.id !== '' ? `<span class="rel-id">ID ${escapeHtml(event.id)}</span>` : '';
  const dateHtml = event.dates ? `<span class="event-dates">${escapeHtml(event.dates)}</span>` : '';
  const targetsHtml = renderEventTargets(event.targets);
  const bonusHtml = renderEventBonusTable(event, card.ranks);

  if (card.bandId === 2) {
    const hashSplit = /^(.*?[～~\s])(#.+)$/.exec(event.name);
    const titleHtml = hashSplit
      ? `<h3 class="has-poster-tag"><span class="poster-lead">${escapeHtml(hashSplit[1].trim())}</span><span class="poster-tag">${escapeHtml(hashSplit[2].trim())}</span></h3>`
      : (event.name ? `<h3>${escapeHtml(event.name)}</h3>` : '');
    return `<dd class="event-entry">
      <div class="playbill-head">
        <div class="playbill-masthead"><span>加成活动</span>${idHtml}</div>
        <div class="playbill-hero" data-has-banner="${hasBanner}">
          ${bannerHtml}
          <div class="playbill-info">
            ${titleHtml}
            ${dateHtml}
            ${targetsHtml}
          </div>
        </div>
      </div>
      ${bonusHtml ? `<div class="playbill-body">${bonusHtml}</div>` : ''}
    </dd>`;
  }

  if (card.bandId === 4) {
    return `<dd class="event-entry glass-pane">
      <div class="event-top" data-has-banner="${hasBanner}">
        ${bannerHtml}
        <div class="event-info">
          <div class="event-title-row">${event.name ? `<h3>${escapeHtml(event.name)}</h3>` : ''}${idHtml}</div>
          ${dateHtml}
          ${targetsHtml}
        </div>
      </div>
      ${bonusHtml}
    </dd>`;
  }

  return `<dd class="event-entry">
    <div class="event-top" data-has-banner="${hasBanner}">
      ${bannerHtml}
      <div class="event-info">
        <div class="event-title-row">${event.name ? `<h3>${escapeHtml(event.name)}</h3>` : ''}${idHtml}</div>
        ${showInlineDate ? dateHtml : ''}
        ${targetsHtml}
      </div>
    </div>
    ${bonusHtml}
  </dd>`;
}

function renderGachaEntry(pool, bandId) {
  const hasBanner = Boolean(pool.banner);
  const bannerHtml = hasBanner ? `<div class="gacha-banner-wrap">${img(pool.banner, 'gacha-banner', pool.name)}</div>` : '';
  const roleHtml = pool.role ? `<span class="gacha-role">${escapeHtml(pool.role)}</span>` : '';

  if (bandId === 2) {
    return `<dd class="gacha-entry">
      <span class="ticket-stub"><span class="stub-prefix">ID</span><b>${escapeHtml(pool.id || '—')}</b></span>
      <div class="ticket-body" data-has-banner="${hasBanner}">
        ${bannerHtml}
        <div class="gacha-caption">
          ${pool.name ? `<h3>${escapeHtml(pool.name)}</h3>` : ''}
          ${roleHtml}
        </div>
      </div>
    </dd>`;
  }

  return `<dd class="gacha-entry" data-has-banner="${hasBanner}">
    ${bannerHtml}
    <div class="gacha-caption">
      ${pool.name ? `<h3>${escapeHtml(pool.name)}</h3>` : ''}
      ${(pool.id !== '' || roleHtml) ? `<div class="gacha-meta">
        ${pool.id !== '' ? `<span class="rel-id">ID ${escapeHtml(pool.id)}</span>` : ''}
        ${roleHtml}
      </div>` : ''}
    </div>
  </dd>`;
}

function renderRelations(card) {
  if (!card.hasRelations) return '';
  const hoistIkkaDate = card.bandId === 5 && card.events.length === 1 && card.events[0].dateSpan;
  const eventHeadHtml = hoistIkkaDate
    ? `<dt class="rel-heading has-cal-strip">
        <span class="rel-title">加成活动</span>
        <span class="ikka-cal-inline">
          <span class="cal-strip-label">活动时间</span>
          <span class="cal-strip-range">${escapeHtml(hoistIkkaDate.range)}</span>
          ${hoistIkkaDate.year ? `<span class="cal-strip-year">${escapeHtml(hoistIkkaDate.year)}</span>` : ''}
        </span>
      </dt>`
    : `<dt class="rel-heading"><span>加成活动</span></dt>`;
  const eventsHtml = card.events.length
    ? `<div class="rel-group events-group">
        ${eventHeadHtml}
        ${card.events.map(ev => renderEventEntry(ev, card, !hoistIkkaDate)).join('')}
      </div>`
    : '';
  const gachasHtml = card.gachas.length
    ? `<div class="rel-group gachas-group" data-gacha-count="${card.gachas.length}">
        <dt class="rel-heading"><span>关联卡池</span></dt>
        ${card.gachas.map(pool => renderGachaEntry(pool, card.bandId)).join('')}
      </div>`
    : '';

  if (card.bandId === 5) {
    return `<section class="relations-zone ikka-memo">
      <dl class="relations-list">${eventsHtml}${gachasHtml}</dl>
    </section>`;
  }
  return `<section class="relations-zone"><dl class="relations-list">${eventsHtml}${gachasHtml}</dl></section>`;
}

function renderSkillsZone(card) {
  if (!card.skills.length) return '';
  const counts = card.skills.map(s => s.colCount).filter(n => n > 0);
  const maxLv = counts.length ? Math.max(...counts) : 0;
  const rangeLabel = maxLv > 1 ? `Lv.1 → ${maxLv}` : maxLv === 1 ? 'Lv.1' : '';
  const tierLabelW = estimateTierLabelWidth(card.skills);
  const articles = card.skills.map(skill => renderSkillArticle(skill, card.bandId)).join('');
  const header = `<div class="section-head"><h2>支援技能</h2>${rangeLabel ? `<span class="range-tag">${escapeHtml(rangeLabel)}</span>` : ''}</div>`;

  if (card.bandId === 4) {
    return `<section class="skills-zone millsage-window-zone" style="--tier-label-w:${tierLabelW}px">
      ${header}
      <div class="church-window">
        <img class="window-crest" src="themes/millsage-lancet-crest.svg" alt="" aria-hidden="true">
        <div class="window-glass">${articles}</div>
      </div>
    </section>`;
  }
  if (card.bandId === 5) {
    return `<section class="skills-zone ikka-setlist" style="--tier-label-w:${tierLabelW}px">
      ${header}
      <div class="skills-list">${articles}</div>
      <span class="lower-corner-tape" aria-hidden="true"></span>
    </section>`;
  }
  return `<section class="skills-zone" style="--tier-label-w:${tierLabelW}px">
    ${header}
    <div class="skills-list">${articles}</div>
  </section>`;
}

function renderDocument(card) {
  const themeCss = `themes/${card.band.slug}.css`;
  const metaParts = [];
  if (card.id !== '') metaParts.push(`<span class="card-id">ID ${escapeHtml(card.id)}</span>`);
  if (card.category) {
    metaParts.push(`<span class="category-badge ${card.isLimited ? 'is-limited' : 'is-perm'}">${escapeHtml(card.category)}</span>`);
  }
  const traitsHtml = metaParts.length ? `<span class="meta-traits">${metaParts.join('')}</span>` : '';
  const dateHtml = card.startDate ? `<span class="release-date">实装时间 ${escapeHtml(card.startDate)}</span>` : '';
  const metaRow = (traitsHtml || dateHtml) ? `<div class="meta-row">${traitsHtml}${dateHtml}</div>` : '';

  const artSection = card.art ? `<div class="hero-mount">
    <figure class="support-art">
      ${img(card.art, 'scene', card.title)}
      ${img(card.frame, 'card-frame', '')}
      ${card.attribute ? img(card.attribute.image, 'corner-attr', card.attribute.name) : ''}
      ${img(card.emblem, 'corner-emblem', card.band.name)}
      ${img(card.rarityImage, 'corner-rarity', card.rarityName)}
    </figure>
  </div>` : '';

  const leftTablesHtml = (card.stats.length || card.growth.length)
    ? `<div class="left-tables">
        ${renderStatsTable(card.stats)}
        ${renderGrowthTable(card.ranks, card.growth)}
      </div>`
    : '';

  const titleBlockHtml = (card.title || card.originalTitle || metaRow)
    ? `<div class="title-block">
        ${card.title ? `<h1>${escapeHtml(card.title)}</h1>` : ''}
        ${card.originalTitle ? `<p class="jp-title" lang="ja">${escapeHtml(card.originalTitle)}</p>` : ''}
        ${metaRow}
      </div>`
    : '';

  const leftLeaf = `<section class="leaf left">
    <header class="identity-head">
      ${img(card.wordmark, 'band-wordmark', card.band.name)}
      ${card.members.length ? `<p class="members-line" data-member-count="${card.members.length}">${formatMembers(card.members)}</p>` : ''}
    </header>
    ${artSection}
    ${titleBlockHtml}
    ${leftTablesHtml}
  </section>`;

  const rightLeaf = `<section class="leaf right">
    ${renderSkillsZone(card)}
    ${renderRelations(card)}
  </section>`;

  const mainSheet = `<main class="foldsheet" data-band-id="${card.bandId}" data-has-relations="${card.hasRelations}" data-gacha-count="${card.gachas.length}" data-member-count="${card.members.length}">
    ${leftLeaf}
    ${rightLeaf}
  </main>`;

  let stageMarkup = mainSheet;
  if (card.bandId === 2) {
    stageMarkup = `<div class="ave-stage">
      <div class="ave-apron" aria-hidden="true"></div>
      <div class="ave-book">
        <div class="ave-print" aria-hidden="true">
          <i class="ave-border"></i>
          <i class="ave-fold"></i>
        </div>
        ${mainSheet}
      </div>
    </div>`;
  } else if (card.bandId === 4) {
    stageMarkup = `<div class="millsage-stage">
      ${mainSheet}
    </div>`;
  } else if (card.bandId === 5) {
    stageMarkup = `<div class="wall-study live-wall ikka-wall" data-floor="like" data-edition="press" data-accent="cover-paint" data-matte-paint="" data-has-relations="${card.hasRelations}">
      ${mainSheet}
    </div>`;
  }

  const docTitle = card.title ? `${card.title} — ${card.band.name}` : card.band.name;
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>${escapeHtml(docTitle)}</title>
  <link rel="stylesheet" href="fonts.css">
  <link rel="stylesheet" href="themes/common.css">
  <link rel="stylesheet" href="${themeCss}">
</head>
<body>
  ${stageMarkup}
</body>
</html>`;
}


return model => renderDocument(normalizeCard(model));
})();
