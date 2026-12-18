const notebook = (() => {
const escape = value => String(value).replace(/[&<>"']/g, ch => (
  {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch]
));
const image = (name, cls, alt = '') =>
  `<img class="${cls}" src="${escape(asset(name))}" alt="${escape(alt)}">`;
const cell = (tag, value) => `<${tag}>${escape(value)}</${tag}>`;
const rankRow = values => `<tr>${values.map(value => cell('td', value)).join('')}</tr>`;
const rankHead = ranks => `<tr>${['留影 Rank', ...ranks].map(value => cell('th', value)).join('')}</tr>`;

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
  const rows = skill.rows.map(({label:before,values:v})=>({before,values:v.slice(0,-1),lv5:v[4],after:skill.name.startsWith("LIFE回复")?"LIFE":""})).map(row => ({
    row,
    lv5: row.lv5,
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
    <div class="skillhead">${image(skill.icon,'icon')}<span class="role">${escape(skill.role)}</span><h3>${title}</h3>${skillId(skill.skillId)}</div>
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
    <div class="ticket-meta">${idLabel(pool)}${pool.role ? `<span class="print-role">${escape(pool.role)}</span>` : ''}</div></div></div></dd>`).join('');
  const gachas = rows ? `<div class="gachas"><dt><span>关联卡池</span></dt>${rows}</div>` : '';
  return events || gachas ? `<dl class="relations">${events}${gachas}</dl>` : '';
}

function documentFor(card) {
  if (card.bandId !== 1 && !(card.bandId===0 && card.bandIds.join(',')==='1,2,3,4,5')) throw new Error('This template expects a MyGO!!!!! card (bandId 1).');
  const hasRelations = card.events.length > 0 || card.gachas.length > 0;
  const members = card.members.map((name,i) => `<span>${escape(name)}${i < card.members.length-1 ? '、' : ''}</span>`).join('');
  const stats = card.stats.map(([level,...values]) =>
    `<tr><th scope="row">${escape(level)}</th>${values.map(value => cell('td',value)).join('')}</tr>`).join('');
  const relHtml = hasRelations ? relations(card) : '';
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>${escape(card.title)}</title>
    <link rel="stylesheet" href="notebook/theme.css">
    <main class="foldsheet" data-band-id="1" data-has-relations="${hasRelations}">
    <section class="leaf left art-page"><header><div class="member-heading">${image('wordmark-1.png','wordmark','MyGO!!!!!')}<p class="names">${members}</p></div></header>
    <div class="hero-print"><div class="photo-mount">
    <figure class="art">${image(card.art,'scene',card.title)}${image(card.frame,'frame')}${image(card.attribute.image,'attr',card.attribute.name)}${image(card.rarity.image,'rarity',card.rarity.name)}${image('band_Icon_mygo.png','emblem','MyGO!!!!!')}</figure></div>
    <div class="print-title"><h1><span>${escape(card.title)}</span></h1><p lang="ja">${escape(card.originalTitle)}</p></div>
    <div class="meta"><span class="traits"><span class="card-id">ID ${escape(card.id)}</span><span class="category">${escape(card.category)}</span></span><span class="release-date">实装时间 ${escape(card.startDate)}</span></div></div>
    <div class="level-sheet"><section class="base-block"><h2>等级基础值</h2><table class="stats">
    <thead><tr>${['等级','表演','技巧','形象'].map(value => cell('th',value)).join('')}</tr></thead><tbody>${stats}</tbody></table></section>
    <div class="growth"><h2>留影培养</h2><table class="levels"><thead>${rankHead(card.ranks)}</thead>
    <tbody>${card.growth.map(rankRow).join('')}</tbody></table></div></div></section>
    <section class="leaf right lyric-page"><div class="skill-print intl-skills"><div class="sectionhead"><h2>支援技能<small class="skill-range">Lv.1 → 5</small></h2></div>
    ${card.skills.map(skillPanel).join('')}</div>${relHtml}</section></main></html>`;
}


const modify=(html,c)=>{
  if(c.bandId===3)return html;
  let extra='<link rel="stylesheet" href="fontsource/noto-sans-sc/wght.css"><style>@font-face{font-family:AlbumPen;font-weight:100 900;src:url("media/LXGWWenKai-Medium.ttf")} .tier-table td{white-space:nowrap} .game-copy .clause{white-space:normal}';
  if(!c.bandId){
    const logos=[1,2,3,4,5].map(n=>'<img style="width:16%;height:52px;object-fit:contain" src="media/wordmark-'+n+'.png">').join('');
    html=html.replace(/<img class="wordmark"[^>]+>/, '<div class="all-band">'+logos+'</div>').replace(/<img class="emblem"[^>]+>/,'').replace('data-band-id="1"','data-band-id="0"');
    extra+='.member-heading{display:block!important}.all-band{display:flex;align-items:center;justify-content:space-between;width:100%}.names{font-size:20px;text-align:center;margin-top:6px}.left:before,.left:after,.right:after,.sectionhead:after,article:before{background-image:none!important}.left,.right{background-color:#f1f4f6!important;background-image:linear-gradient(145deg,#edf1fa,#f4f6ee)!important}';
  }
  if(!c.bandId){
    const level=html.match(/<div class="level-sheet">[\s\S]+?<\/table><\/div><\/div>/)[0];
    const growth=level.slice(level.indexOf('<div class="growth">'),-6);
    html=html.replace(growth,'').replace('</section></main>',growth+'</section></main>');
    extra+='.left:after{display:none!important}.right .growth{margin-top:26px;padding:10px 0}.right{display:flex;flex-direction:column;justify-content:space-between}.right .growth h2{font-size:24px}.right .growth table{font-size:20px}';
  }
  return html.replace('<main ',extra+'</style><main ');
};

return model => modify(documentFor(model), model);
})();
