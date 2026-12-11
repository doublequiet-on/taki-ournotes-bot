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

function resolveLv5Value(skill, row, totalRows) {
  const desc = skill.description || '';
  const before = row.before || '';
  const after = row.after || '';
  const parts = desc.split(/若为「[^」]+」成员/);
  const baseText = parts[0] || '';
  const condText = parts[1] || '';
  const isMemberRow = /成员/.test(before);
  const scope = isMemberRow ? condText : (totalRows > 1 ? baseText : desc);
  if (after === 'LIFE') {
    const m = scope.match(/LIFE回复\s*(\d+(?:\.\d+)?)/);
    if (m) return m[1];
  }
  const escapedAfter = after.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  if (after === '次') {
    const cadence = scope.match(/每(?:达成)?\s*(\d+(?:\.\d+)?)次/);
    if (cadence) return cadence[1];
  }
  const matches = [...scope.matchAll(new RegExp(`(\\d+(?:\\.\\d+)?)${escapedAfter}`, 'g'))];
  if (matches.length === 1) return matches[0][1];
  return null;
}

function formatDescription(description) {
  const rawLines = description.split(/\r?\n/);
  const blocks = [];
  let inCond = false;
  for (const line of rawLines) {
    const marked = escape(line).replace(
      /(SUPER LUCKY|LUCKY|BAD|LIFE回复\d+|\d+(?:\.\d+)?(?:次|秒|%)|GREAT|PERFECT|GOOD)/g,
      match => {
        if (match.startsWith('LIFE回复')) {
          return `LIFE回复<b>${match.slice('LIFE回复'.length)}</b>`;
        }
        return `<b>${match}</b>`;
      }
    );
    const clauses = marked.split(/(?<=，)/u);
    const lineHtml = `<span>${clauses.map(clause => `<span class="clause">${clause}</span>`).join('')}</span>`;
    if (line.startsWith('若为「')) {
      inCond = true;
      blocks.push({cond: true, html: lineHtml});
    } else if (inCond) {
      blocks[blocks.length - 1].html += lineHtml;
    } else {
      blocks.push({cond: false, html: lineHtml});
    }
  }
  return blocks.map(b => b.cond ? `<div class="member-cond">${b.html}</div>` : `<div class="base-copy">${b.html}</div>`).join('');
}

function skillPanel(skill) {
  const suffix = skill.name.indexOf('（');
  const title = suffix < 0 ? escape(skill.name) :
    escape(skill.name.slice(0, suffix)) + '<span>' + escape(skill.name.slice(suffix)) + '</span>';
  const copyHtml = formatDescription(skill.description);
  const rows = skill.lowerLevels.map(row => ({
    row,
    lv5: resolveLv5Value(skill, row, skill.lowerLevels.length),
  }));
  const hasLv5 = rows.every(r => r.lv5 !== null);
  const sharedUnit = rows.every(r => r.row.after === 'LIFE') ? 'LIFE' : '';
  const heads = hasLv5 ? ['Lv.1', 'Lv.2', 'Lv.3', 'Lv.4', 'Lv.5'] : ['Lv.1', 'Lv.2', 'Lv.3', 'Lv.4'];
  const thead = `<thead><tr><th class="unit-head">${escape(sharedUnit)}</th>${heads.map((h, i) => `<th${hasLv5 && i === heads.length - 1 ? ' class="is-max"' : ''}>${h}</th>`).join('')}</tr></thead>`;
  const tbodyRows = rows.map(({row, lv5}) => {
    const unit = sharedUnit ? '' : (row.after || '');
    const vals = [...row.values.map(v => `${v}${unit}`)];
    if (hasLv5) vals.push(`${lv5}${unit}`);
    const tds = vals.map((v, i) => `<td${hasLv5 && i === vals.length - 1 ? ' class="is-max"' : ''}>${escape(v)}</td>`).join('');
    return `<tr><th scope="row">${escape(row.before)}</th>${tds}</tr>`;
  }).join('');
  const braceClass = rows.length > 1 ? ' has-brace' : '';
  const tierTable = `<table class="tier-table${braceClass}">${thead}<tbody>${tbodyRows}</tbody></table>`;
  return `<article data-role="${escape(skill.role)}">
    <div class="skillhead">${image(skill.icon,'icon')}<span class="role">${escape(skill.role)}</span><h3>${title}</h3></div>
    <div class="game-copy">${copyHtml}</div>${tierTable}</article>`;
}

function eventEntry(event, card) {
  const marks = event.targets.map(group => `<span>${escape(group.label)}${group.icons.map(icon => image(icon.image,'game-mark',icon.name)).join('')}</span>`).join('');
  const bonusRows = event.bonuses.map((row, idx) =>
    `<tr class="${idx === 0 ? 'bonus-total' : 'bonus-sub'}">${row.map((value, ci) => `<td${ci === row.length - 1 ? ' class="is-max"' : ''}>${escape(value)}</td>`).join('')}</tr>`
  ).join('');
  return `<dd><div class="event-top"><div class="clipping">${image(event.banner,'banner',event.name)}</div>
    <div class="event-info"><div class="event-meta"><span class="relation-id">ID ${escape(event.id)}</span><h3>${escape(event.name)}</h3></div>
    <p class="targets">${marks}</p></div></div>
    <div class="event-readings"><p class="scope">${escape(event.scope)}</p><table class="levels">
    <tbody>${rankHead(card.ranks)}${bonusRows}</tbody></table></div></dd>`;
}

function relations(card) {
  const events = card.events.length ? `<div class="events"><dt>加成活动</dt>${card.events.map(e => eventEntry(e,card)).join('')}</div>` : '';
  const seen = new Set();
  const pools = card.gachas.filter(pool => {
    if (seen.has(pool.id)) return false;
    seen.add(pool.id);
    return true;
  });
  const idLabel = pool => `<span class="print-id relation-id">ID ${escape(pool.id)}</span>`;
  const rows = pools.map(pool => `<dd><div class="ticket-inner">
    ${image(pool.banner,'poolart',pool.name)}<div class="relation-caption"><h3>${escape(pool.name)}</h3>
    <div class="ticket-meta">${pools.length > 1 ? idLabel(pool) : ''}${pool.role ? `<span class="print-role">${escape(pool.role)}</span>` : ''}</div></div></div></dd>`).join('');
  const gachas = rows ? `<div class="gachas"><dt><span>关联卡池</span>${pools.length === 1 ? idLabel(pools[0]) : ''}</dt>${rows}</div>` : '';
  return events || gachas ? `<dl class="relations">${events}${gachas}</dl>` : '';
}

function documentFor(card) {
  if (card.bandId !== 1) throw new Error('This template expects a MyGO!!!!! card (bandId 1).');
  const hasRelations = card.events.length > 0 || card.gachas.length > 0;
  const members = card.members.map((name,i) => `<span>${escape(name)}${i < card.members.length-1 ? '、' : ''}</span>`).join('');
  const stats = card.stats.map(([level,...values]) =>
    `<tr><th scope="row">${escape(level)}</th>${values.map(value => cell('td',value)).join('')}</tr>`).join('');
  const catClass = card.category === '常驻' ? 'category-pill is-perm' : 'category-pill is-limited';
  const relHtml = hasRelations ? relations(card) : '';
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>${escape(card.title)}</title>
    <base href="${localURL('./')}/"><link rel="stylesheet" href="theme.css">
    <main class="foldsheet" data-band-id="1" data-has-relations="${hasRelations}">
    <section class="leaf left art-page"><header><div class="member-heading">${image('wordmark-1.png','wordmark','MyGO!!!!!')}<p class="names">${members}</p></div></header>
    <div class="hero-print"><div class="photo-mount">
    <figure class="art">${image(card.art,'scene',card.title)}${image(card.frame,'frame')}${image(card.attribute.image,'attr',card.attribute.name)}${image(card.rarity.image,'rarity',card.rarity.name)}${image('band_Icon_mygo.png','emblem','MyGO!!!!!')}</figure></div>
    <div class="print-title"><h1><span>${escape(card.title)}</span></h1><p lang="ja">${escape(card.originalTitle)}</p></div>
    <div class="meta"><span class="traits"><span class="card-id">ID ${escape(card.id)}</span><span class="${catClass}">${escape(card.category)}</span></span><span class="release-date">实装时间 ${escape(card.startDate)}</span></div></div>
    <div class="level-sheet"><section class="base-block"><h2>等级基础值</h2><table class="stats">
    <thead><tr>${['等级','表演','技巧','形象'].map(value => cell('th',value)).join('')}</tr></thead><tbody>${stats}</tbody></table></section>
    <div class="growth"><h2>留影培养</h2><table class="levels"><thead>${rankHead(card.ranks)}</thead>
    <tbody>${card.growth.map(rankRow).join('')}</tbody></table></div></div></section>
    <section class="leaf right lyric-page"><div class="skill-print intl-skills"><div class="sectionhead"><h2>支援技能<small class="skill-range">Lv.1 → 5</small></h2></div>
    ${card.skills.map(skillPanel).join('')}</div>${relHtml}</section></main></html>`;
}

async function checkPrintedFonts(page) {
  const selector = 'main *';
  const labels = await page.locator(selector).evaluateAll(elements => elements.map(el =>
    [...el.childNodes].filter(node => node.nodeType === Node.TEXT_NODE)
      .map(node => node.textContent).join('').trim()));
  const session = await page.context().newCDPSession(page);
  try {
    await session.send('DOM.enable');
    await session.send('CSS.enable');
    const {root} = await session.send('DOM.getDocument');
    const {nodeIds} = await session.send('DOM.querySelectorAll', {nodeId:root.nodeId,selector});
    if (nodeIds.length !== labels.length) throw new Error('Preview changed during font check');
    const used = new Set();
    for (const [index,label] of labels.entries()) {
      if (!label) continue;
      const {fonts} = await session.send('CSS.getPlatformFontsForNode', {nodeId:nodeIds[index]});
      const printed = fonts.filter(font => font.glyphCount > 0);
      if (!printed.length) throw new Error('No printed glyphs for ' + label);
      for (const font of printed) {
        if (!font.isCustomFont || !/^MyGO(?:Lyric)?Notebook-(Regular|Medium)$/.test(font.postScriptName))
          throw new Error('Unexpected font ' + font.postScriptName + ' in ' + label);
        used.add(font.postScriptName);
      }
    }
    console.log('Printed fonts (' + labels.filter(Boolean).length + ' text elements): ' + [...used].join(', '));
  } finally {
    await session.detach();
  }
}

async function main() {
  const [input = path.join(__dirname,'examples','card-52.json'), requestedOutput] = process.argv.slice(2);
  const card = JSON.parse(await fs.readFile(input,'utf8'));
  const output = requestedOutput || path.join(__dirname,'out',`card-${card.id}@3x.png`);
  const html = documentFor(card);
  const browser = await chromium.launch({executablePath:process.env.BROWSER_PATH || undefined});
  try {
    const page = await browser.newPage({viewport:{width:1280,height:960},deviceScaleFactor:3});
    const url = localURL('preview.html');
    await page.route(url, route => route.fulfill({contentType:'text/html; charset=utf-8',body:html}));
    await page.goto(url);
    await page.evaluate(async () => {
      await Promise.all([...document.images].map(image => image.decode()));
      await document.fonts.ready;
      for (const family of ['MyGO Lyrics','MyGO Figures']) {
        if (![...document.fonts].some(font => font.family.replace(/["']/g,'') === family && font.status === 'loaded')) {
          throw new Error('Missing preview font: ' + family);
        }
      }
    });
    await checkPrintedFonts(page);
    const sheet = page.locator('main');
    const clipped = await sheet.evaluate(main => [...main.querySelectorAll('td,th,.skillhead,.relation-caption')].filter(el => el.scrollWidth > el.clientWidth+1).map(el => el.textContent));
    if (clipped.length) throw new Error('Clipped content: '+clipped.join(' | '));
    await fs.mkdir(path.dirname(output), {recursive:true});
    await sheet.screenshot({path:output,type:'png'});
    await sheet.screenshot({path:output.replace(/(?:@3x)?\.png$/i,'-preview.png'),scale:'css',type:'png'});
    console.log(path.resolve(output));
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode=1; });
