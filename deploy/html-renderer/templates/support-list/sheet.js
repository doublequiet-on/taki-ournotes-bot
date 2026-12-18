'use strict';
const {groups, locale, notice, missions = {}} = window.__TAKI__;

function missionMark(mission) {
  const mark = document.createElement('i');
  mark.className = 'mission';
  mark.dataset.kind = mission;
  mark.setAttribute('aria-label', mission);
  if (missions[mission]) {
    mark.style.setProperty('--art', 'url(' + missions[mission] + ')');
  } else {
    mark.textContent = mission[0];
  }
  return mark;
}

const sheet = document.querySelector('#sheet');
if (window.__TAKI__.dateLabel) {
  const dates = document.createElement('div');
  dates.className = 'date-filter';
  dates.textContent = window.__TAKI__.dateLabel;
  sheet.append(dates);
}
document.documentElement.lang = locale === 'zh' ? 'zh-CN' : locale;

function el(tag, cls, ...parts) {
  const node = document.createElement(tag);
  node.className = cls;
  node.append(...parts);
  return node;
}
function picture(src, alt, cls) {
  if (!src) return el('span', cls + ' missing', alt);
  const img = new Image();
  img.src = src;
  img.alt = alt;
  img.className = cls;
  return img;
}
function portraitGroup(people) {
  const group = el('aside', 'party ' + (people.length === 1 ? 'single' : people.length < 4 ? 'small' : 'many'));
  for (const person of people) {
    const parts = person.name.split(' / ');
    const name = el('b', 'name', el('span', 'full', parts.pop()));
    for (const stage of parts) name.prepend(el('span','stage',stage));
    const entry = el('div', 'person', picture(person.face, '', 'face'), name);
    entry.style.setProperty('--accent', person.color);
    entry.dataset.person = person.id;
    group.append(entry);
  }
  return group;
}
function formatReading(raw) {
  const match = raw.match(/^(上限|最多|最大|Cap |Max )?([+-]?\d+(?:\.\d+)?)(%|秒|次|回| LIFE|×|s)$/);
  if (!match) return el('b','value',raw);
  const [,lead,value,unit] = match;
  const b = el('b','value',value,el('span','unit',unit));
  if (lead) b.prepend(el('span','limit',lead));
  return b;
}
function tile(card) {
  const art = el('div','art',picture(card.art,'—','banner'),
    picture(card.rarity && 'media/frame-'+card.rarity+'.png','','frame'),
    picture(card.attribute && 'media/attr-'+card.attribute+'.png',card.attributeName,'attribute'));
  art.append(el('span','copy','#',el('strong','id',String(card.id))));
  const node = el('article','tile',art);
  node.dataset.id = card.id;
  const skills = el('div','skills');
  for (const s of card.skills) {
    const top = el('div', 'heading', picture(s.icon, s.label, 'icon'), s.heading);
    if (s.mission) top.append(missionMark(s.mission));
    skills.append(el('div', 'skill', top, formatReading(s.reading)));
  }
  node.append(skills);
  return node;
}
if (groups.every(g=>g.people.length===1)) sheet.classList.add('solo');
for (const group of groups) {
  const row = el('section','group',portraitGroup(group.people),el('div','tiles',...group.cards.map(tile)));
  if (group.bandStart) row.classList.add('band-start');
  if (group.people.length === 2) row.firstChild.classList.add('pair');
  sheet.append(row);
}
if (notice) sheet.append(el('footer','notice',notice));

window.takiReady = (async()=>{
  await Promise.all([...document.images].map(i=>i.decode()));
  await document.fonts.ready;
  for (const item of sheet.querySelectorAll('.heading, .value')) {
    const available = item.parentElement.clientWidth - 6;
    const width = item.getBoundingClientRect().width;
    if (width > available) item.style.transform = 'scaleX(' + available/width + ')';
  }
})();
