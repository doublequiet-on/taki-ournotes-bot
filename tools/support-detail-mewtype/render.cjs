const fs = require('node:fs/promises');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright-core');

const localURL = file => pathToFileURL(path.resolve(__dirname, file)).href;
const escape = value => String(value).replace(/[&<>"']/g, ch => (
  {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch]
));
const asset = name => localURL(path.join('.cache', name));
const image = (name, cls, alt = '') =>
  `<img class="${cls}" src="${escape(asset(name))}" alt="${escape(alt)}">`;
const cell = (tag, value) => `<${tag}>${escape(value)}</${tag}>`;
const rankRow = values => `<tr>${values.map(value => cell('td', value)).join('')}</tr>`;
const rankHead = ranks => `<tr>${['留影 Rank', ...ranks].map(value => cell('th', value)).join('')}</tr>`;

function resolveLv5Cell(skill, row, totalRows) {
  const desc = skill.description || '';
  const before = row.before || '';
  const after = row.after || '';
  const escapedAfter = after.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  // Duration upgrades from "开始后 N 秒内" at Lv.1-4 to full "激奏期间" at Lv.5.
  if (before.includes('开始后') && after.includes('秒') && /激奏期间/.test(desc) && !new RegExp(`\\d+(?:\\.\\d+)?${escapedAfter}`).test(desc)) {
    return '全程';
  }
  const parts = desc.split(/若为「[^」]+」成员/);
  const baseText = parts[0] || '';
  const condText = parts[1] || '';
  const isMemberRow = /成员/.test(before);
  const scope = isMemberRow ? condText : (totalRows > 1 ? baseText : desc);
  const anchor = before.replace(/^.*成员/, '').replace(/^通常/, '').trim();
  if (anchor) {
    const escapedAnchor = anchor.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const anchored = scope.match(new RegExp(`${escapedAnchor}\\s*(\\d+(?:\\.\\d+)?)${escapedAfter}`));
    if (anchored) return `${anchored[1]}${after}`;
  }
  const unitMatches = [...scope.matchAll(new RegExp(`(\\d+(?:\\.\\d+)?)${escapedAfter}`, 'g'))];
  if (unitMatches.length === 1) {
    return `${unitMatches[0][1]}${after}`;
  }
  return null;
}

function formatDescription(description, highlightFullDuration) {
  const rawLines = description.split(/\r?\n/);
  const blocks = [];
  let inCond = false;
  const pattern = highlightFullDuration
    ? /(若为「[^」]+」成员|JUST激奏期间|\d+(?:\.\d+)?(?:次|秒|%)|GREAT|PERFECT|GOOD)/g
    : /(若为「[^」]+」成员|\d+(?:\.\d+)?(?:次|秒|%)|GREAT|PERFECT|GOOD)/g;
  for (const line of rawLines) {
    const marked = escape(line).replace(
      pattern,
      match => match.startsWith('若为') ? `<em class="cond-tag">${match}</em>` : `<b>${match}</b>`
    );
    if (line.startsWith('若为「')) {
      inCond = true;
      blocks.push({cond: true, html: `<span>${marked}</span>`});
    } else if (inCond) {
      blocks[blocks.length - 1].html += `<span>${marked}</span>`;
    } else {
      blocks.push({cond: false, html: `<span>${marked}</span>`});
    }
  }
  return blocks.map(b => b.cond ? `<div class="member-cond">${b.html}</div>` : `<div class="base-copy">${b.html}</div>`).join('');
}

function skillPanel(skill) {
  const suffix = skill.name.indexOf('（');
  const title = suffix < 0 ? escape(skill.name) :
    escape(skill.name.slice(0, suffix)) + '<span>' + escape(skill.name.slice(suffix)) + '</span>';
  const resolved = skill.lowerLevels.map(row => ({
    row,
    lv5: resolveLv5Cell(skill, row, skill.lowerLevels.length),
  }));
  const hasLv5 = resolved.every(item => item.lv5 !== null);
  const hasFullDuration = resolved.some(item => item.lv5 === '全程');
  const copyHtml = formatDescription(skill.description, hasFullDuration);
  const headers = hasLv5 ? ['Lv.1', 'Lv.2', 'Lv.3', 'Lv.4', 'Lv.5'] : ['Lv.1', 'Lv.2', 'Lv.3', 'Lv.4'];
  const headHtml = `<div class="tier-row tier-head-row cols-${headers.length}"><span class="tier-key"></span><div class="tier-strip cols-${headers.length}">${headers.map((h, ci) => `<span class="tier-colhead${hasLv5 && ci === headers.length - 1 ? ' is-max' : ''}">${h}</span>`).join('')}</div></div>`;
  const rowsHtml = resolved.map(({row, lv5}) => {
    const after = row.after || '';
    const cells = row.values.map(v => `${v}${after}`);
    if (hasLv5) cells.push(lv5);
    const cellsHtml = cells.map((val, ci) => {
      const isMax = hasLv5 && ci === cells.length - 1;
      return `<span class="tier-cell${isMax ? ' is-max' : ''}">${escape(val)}</span>`;
    }).join('');
    return `<div class="tier-row cols-${headers.length}"><span class="tier-key">${escape(row.before || '')}</span><div class="tier-strip cols-${headers.length}">${cellsHtml}</div></div>`;
  }).join('');
  return `<article><div class="filter-rail">${image(skill.icon,'icon')}<div class="role">${escape(skill.role)}</div></div>
    <div class="filter-body"><h3>${title}</h3><div class="game-copy">${copyHtml}</div><div class="tier-grid">${headHtml}${rowsHtml}</div></div></article>`;
}

function eventEntry(event, card) {
  const marks = event.targets.map(group => `<span>${escape(group.label)}${group.icons.map(icon => image(icon.image,'game-mark',icon.name)).join('')}</span>`).join('');
  return `<dd><div class="browser-toolbar"><div class="record-address">
    <span class="address-card">留影卡 ID ${escape(card.id)}</span><span class="address-record">活动 <span class="print-id relation-id">ID ${escape(event.id)}</span></span>
    </div></div><div class="window-content"><section class="event index-entry"><div class="source">
    ${image(event.banner,'banner',event.name)}<div class="print-caption relation-caption"><h3>${escape(event.name)}</h3><p class="targets">${marks}</p></div>
    </div><div class="event-readings"><p class="scope">${escape(event.scope)}</p><table class="levels">
    <tbody>${rankHead(card.ranks)}${event.bonuses.map(rankRow).join('')}</tbody></table></div></section></div></dd>`;
}

function relations(card) {
  const events = card.events.length ? `<div class="events web-window"><dt><span class="browser-tab">加成活动</span></dt>${card.events.map(e => eventEntry(e,card)).join('')}</div>` : '';
  const seen = new Set();
  const pools = card.gachas.filter(pool => {
    if (seen.has(pool.id)) return false;
    seen.add(pool.id);
    return true;
  });
  const idLabel = pool => `<span class="print-id relation-id">ID ${escape(pool.id)}</span>`;
  const rows = pools.map(pool => `<dd><div class="window-content"><section class="related index-entry"><div class="source">
    ${image(pool.banner,'poolart',pool.name)}<div class="print-caption relation-caption"><h3>${escape(pool.name)}</h3>
    <div class="pool-meta">${idLabel(pool)}${pool.role ? `<span class="print-role">${escape(pool.role)}</span>` : ''}</div></div></div></section></div></dd>`).join('');
  const gachas = rows ? `<div class="gachas web-window gacha-ad"><dt><span class="ad-title">关联卡池</span></dt>${rows}</div>` : '';
  return events || gachas ? `<dl class="relations">${events}${gachas}</dl>` : '';
}

function documentFor(card) {
  if (card.bandId !== 3) throw new Error('This template expects a MewType card (bandId 3).');
  const hasRelations = card.events.length > 0 || card.gachas.length > 0;
  const handles = [[0,0],[50,0],[100,0],[0,50],[100,50],[0,100],[50,100],[100,100]].map(([x,y]) =>
    `<i style="left:${x}%;top:${y}%"></i>`).join('');
  const members = card.members.map((name,i) => `<span>${escape(name)}${i < card.members.length-1 ? '、' : ''}</span>`).join('');
  const stats = card.stats.map(([level,...values]) =>
    `<tr><th scope="row">${escape(level)}</th>${values.map(value => cell('td',value)).join('')}</tr>`).join('');
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>${escape(card.title)}</title>
    <base href="${localURL('./')}/"><link rel="stylesheet" href="node_modules/@fontsource-variable/roboto/wght.css">
    <link rel="stylesheet" href="node_modules/@fontsource-variable/noto-sans-sc/wght.css"><link rel="stylesheet" href="theme.css">
    <main class="foldsheet" data-band-id="3" data-has-relations="${hasRelations}"><div class="desktop-bar" aria-hidden="true"><img class="bar-maru" src="art/maru-edge.svg" alt=""></div>
    <section class="leaf left"><header><div class="member-heading">${image('wordmark-3.png','wordmark','梦限大MewType')}<p class="names">${members}</p></div></header>
    <div class="hero-print"><div class="photo-mount"><div class="preview-heading">画面预览</div>
    <figure class="art">${image(card.art,'scene',card.title)}${image(card.frame,'frame')}${image(card.attribute.image,'attr',card.attribute.name)}${image(card.rarity.image,'rarity',card.rarity.name)}${image('band-3-emblem.png','emblem','梦限大MewType')}<div class="source-outline" aria-hidden="true">${handles}</div></figure></div>
    <div class="print-title"><h1><span>${escape(card.title)}</span></h1><p lang="ja">${escape(card.originalTitle)}</p></div>
    <div class="meta"><span class="traits"><span class="card-id">ID ${escape(card.id)}</span><span class="category">${escape(card.category)}</span></span><span class="release-date">实装时间 ${escape(card.startDate)}</span></div></div>
    <div class="level-sheet"><section class="base-block"><h2>等级基础值</h2><table class="stats">
    <thead><tr>${['等级','表演','技巧','形象'].map(value => cell('th',value)).join('')}</tr></thead><tbody>${stats}</tbody></table></section>
    <div class="growth"><h2>留影培养</h2><table class="levels"><thead>${rankHead(card.ranks)}</thead>
    <tbody>${card.growth.map(rankRow).join('')}</tbody></table></div></div></section>
    <section class="leaf right relation-page"><div class="skill-print intl-skills"><div class="sectionhead"><h2>支援技能<small class="skill-range">Lv.1 → 5</small></h2></div>
    ${card.skills.map(skillPanel).join('')}</div>${relations(card)}</section>
    <div class="desktop-floor" aria-hidden="true"><img class="yokan" src="art/left-yokan-still-giant.svg" alt=""><img class="animal-orbit" src="art/animal-orbit.svg" alt=""></div></main></html>`;
}

async function checkPrintedFonts(page) {
  const session = await page.context().newCDPSession(page);
  try {
    await session.send('DOM.enable');
    await session.send('CSS.enable');
    const {root} = await session.send('DOM.getDocument');
    const {nodeIds} = await session.send('DOM.querySelectorAll', {nodeId:root.nodeId, selector:'main *'});
    const used = new Set();
    for (const nodeId of nodeIds) {
      const {fonts} = await session.send('CSS.getPlatformFontsForNode', {nodeId});
      for (const f of fonts) {
        if (f.glyphCount > 0) used.add(f.postScriptName || f.familyName);
      }
    }
    console.log('Printed fonts:', [...used].sort().join(', '));
  } finally {
    await session.detach();
  }
}

async function main() {
  const [input = path.join(__dirname,'examples/card-63.json'), output = path.join(__dirname,'out/card-63.png')] = process.argv.slice(2);
  const card = JSON.parse(await fs.readFile(input,'utf8'));
  const html = documentFor(card);
  const browser = await chromium.launch({executablePath:process.env.BROWSER_PATH || undefined});
  try {
    const page = await browser.newPage({viewport:{width:1240,height:940},deviceScaleFactor:3});
    const url = localURL('preview.html');
    await page.route(url, route => route.fulfill({contentType:'text/html; charset=utf-8',body:html}));
    await page.goto(url);
    await page.evaluate(async () => {
      await Promise.all([...document.images].map(image => image.decode()));
      await document.fonts.ready;
      for (const family of ['Maoken Assorted Sans','AlbumPen','Roboto Variable','Noto Sans SC Variable']) {
        if (![...document.fonts].some(font => font.family.replace(/["']/g,'') === family && font.status === 'loaded')) {
          throw new Error('Missing preview font: ' + family);
        }
      }
    });
    await checkPrintedFonts(page);
    const sheet = page.locator('main');
    const clipped = await sheet.evaluate(main => [...main.querySelectorAll('td,th,.filter-body,.relation-caption,.tier-cell')].filter(el => el.scrollWidth > el.clientWidth+1).map(el => el.textContent));
    if (clipped.length) throw new Error('Clipped content: '+clipped.join(' | '));
    await fs.mkdir(path.dirname(output), {recursive:true});
    await sheet.screenshot({path:output,type:'png'});
    console.log(path.resolve(output));
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode=1; });
