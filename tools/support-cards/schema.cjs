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
    frame: String(raw.frame || 'frame-SSR-support.png').trim(),
    rarityImage: String(raw.rarityImage || 'RarityIconCenter_SSR.png').trim(),
    rarityName: String(raw.rarityName || 'SSR').trim(),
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

module.exports = {
  BANDS,
  escapeHtml,
  highlightClause,
  parseDescription,
  splitSkillName,
  normalizeCard,
};
