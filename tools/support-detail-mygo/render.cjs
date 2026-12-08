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

function skillPanel(skill) {
  const suffix = skill.name.indexOf('（');
  const title = suffix < 0 ? escape(skill.name) :
    escape(skill.name.slice(0, suffix)) + '<span>' + escape(skill.name.slice(suffix)) + '</span>';
  const lines = skill.description.split(/\r?\n/).map(line => {
    const marked = escape(line).replace(/(SUPER LUCKY|LUCKY|BAD|\d+(?:\.\d+)?(?:次|秒|%)|GREAT|PERFECT|GOOD)/g, '<b>$1</b>');
    const clauses = marked.split(/(?<=，)/u);
    return `<span>${clauses.map(clause => `<span class="clause">${clause}</span>`).join('')}</span>`;
  }).join('');
  const growth = skill.lowerLevels.map((row,i) => `<div class="lower-levels">
    <span class="grade">${i ? '' : 'Lv.1–4'}</span><span>${escape(row.before)}</span>
    <span class="reading"><b>${row.values.map(escape).join(' / ')}</b> ${escape(row.after)}</span></div>`).join('');
  return `<article data-role="${escape(skill.role)}"><div class="filter-rail">${image(skill.icon,'icon')}<div class="role">${escape(skill.role)}</div></div>
    <div class="filter-body"><h3>${title}</h3><p class="game-copy">${lines}</p>${growth}</div></article>`;
}

function eventEntry(event, card) {
  const marks = event.targets.map(group => `<span>${escape(group.label)}${group.icons.map(icon => image(icon.image,'game-mark',icon.name)).join('')}</span>`).join('');
  return `<dd><div class="event-line">
    <span class="relation-id">ID ${escape(event.id)}</span>
    </div><div class="window-content"><section class="event index-entry"><div class="source">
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
    ${pool.role ? `<p class="print-role">${escape(pool.role)}</p>` : ''}${pools.length > 1 ? idLabel(pool) : ''}</div></div></section></div></dd>`).join('');
  const gachas = rows ? `<div class="gachas web-window gacha-ad"><dt><span class="ad-title">关联卡池</span>${pools.length === 1 ? idLabel(pools[0]) : ''}</dt>${rows}</div>` : '';
  return events || gachas ? `<dl class="relations">${events}${gachas}</dl>` : '';
}

function documentFor(card) {
  if (card.bandId !== 1) throw new Error('This template expects a MyGO!!!!! card (bandId 1).');
  const members = card.members.map((name,i) => `<span>${escape(name)}${i < card.members.length-1 ? '、' : ''}</span>`).join('');
  const stats = card.stats.map(([level,...values]) =>
    `<tr><th scope="row">${escape(level)}</th>${values.map(value => cell('td',value)).join('')}</tr>`).join('');
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>${escape(card.title)}</title>
    <base href="${localURL('./')}/"><link rel="stylesheet" href="theme.css">
    <main class="foldsheet" data-band-id="1">
    <section class="leaf left"><header><div class="member-heading">${image('wordmark-1.png','wordmark','MyGO!!!!!')}<p class="names">${members}</p></div></header>
    <div class="hero-print"><div class="photo-mount">
    <figure class="art">${image(card.art,'scene',card.title)}${image(card.frame,'frame')}${image(card.attribute.image,'attr',card.attribute.name)}${image(card.rarity.image,'rarity',card.rarity.name)}${image('band_Icon_mygo.png','emblem','MyGO!!!!!')}</figure></div>
    <div class="print-title"><h1><span>${escape(card.title)}</span></h1><p lang="ja">${escape(card.originalTitle)}</p></div>
    <div class="meta"><span class="traits"><span class="card-id">ID ${escape(card.id)}</span><span>${escape(card.category)}</span></span><span>实装时间 ${escape(card.startDate)}</span></div></div>
    <div class="level-sheet"><section class="base-block"><h2>等级基础值</h2><table class="stats">
    <thead><tr>${['等级','表演','技巧','形象'].map(value => cell('th',value)).join('')}</tr></thead><tbody>${stats}</tbody></table></section>
    <div class="growth"><h2>留影培养</h2><table class="levels"><thead>${rankHead(card.ranks)}</thead>
    <tbody>${card.growth.map(rankRow).join('')}</tbody></table></div></div></section>
    <section class="leaf right relation-page"><div class="skill-print intl-skills"><div class="sectionhead"><h2>支援技能<small class="skill-range">Lv.5</small></h2></div>
    ${card.skills.map(skillPanel).join('')}</div>${relations(card)}</section></main></html>`;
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
    const page = await browser.newPage({viewport:{width:1160,height:940},deviceScaleFactor:3});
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
    const clipped = await sheet.evaluate(main => [...main.querySelectorAll('td,th,.filter-body,.relation-caption')].filter(el => el.scrollWidth > el.clientWidth+1).map(el => el.textContent));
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
