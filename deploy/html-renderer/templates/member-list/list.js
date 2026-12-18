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

const sheet = document.getElementById('sheet');
if (window.__TAKI__.dateLabel) {
  const dates = document.createElement('div');
  dates.className = 'date-filter';
  dates.textContent = window.__TAKI__.dateLabel;
  sheet.append(dates);
}
const clone = id => document.getElementById(id).content.firstElementChild.cloneNode(true);
document.documentElement.lang = locale === 'zh' ? 'zh-CN' : locale;

function picture(node, src, fallback = '') {
  if (src) {
    node.src = src;
    node.alt = fallback;
    return;
  }
  const span = document.createElement('span');
  span.className = node.className + ' missing';
  span.textContent = fallback;
  node.replaceWith(span);
}

function badge({icon, label, heading, mission, reading:raw}, index) {
  const [,value,unit] = /^([+-]?\d+(?:\.\d+)?)(%|pt)?$/.exec(raw) || [null, raw];
  const skill = clone('reading');
  picture(skill.querySelector('img'), icon, label);
  const top = skill.querySelector('.label');
  if (heading) {
    const tag = document.createElement('span');
    tag.className = index === 0 ? 'stat' : 'live-tag';
    if (heading.includes('\n')) tag.classList.add('duo');
    if (heading === 'All') tag.classList.add('all');
    if (heading === 'P') tag.classList.add('perfect');
    if (heading === 'LIFE') tag.classList.add('life');
    tag.textContent = heading;
    top.append(tag);
  }
  if (mission) top.append(missionMark(mission));
  const reading = skill.querySelector('b');
  if (!index && value.length > 3) skill.classList.add('wide-value');
  if (!unit && value.endsWith('1')) reading.classList.add('ends-one');
  reading.textContent = value;
  skill.querySelector('.unit').textContent = unit ?? '';
  return skill;
}

function card(entry) {
  const node = clone('member');
  node.dataset.card = entry.id;
  picture(node.querySelector('.tile__media'), entry.art, '—');
  picture(node.querySelector('.frame'), entry.rarity && 'media/frame-' + entry.rarity + '.png');
  picture(node.querySelector('.tile__mark'), entry.attribute && 'media/attr-' + entry.attribute + '.png', entry.attributeName);
  node.querySelector('.skill-strip').append(...entry.skills.map(badge));
  const copy = node.querySelector('.copy');
  copy.querySelector('strong').textContent = entry.id;
  if (String(entry.id).endsWith('1')) copy.classList.add('ends-one');
  if (entry.effect) {
    const effect = document.createElement('div');
    effect.className = 'effect';
    effect.textContent = entry.effect;
    node.append(effect);
  }
  return node;
}

function person(group) {
  const entry = group.people[0];
  const row = clone('person');
  row.dataset.person = entry.id;
  row.setAttribute('aria-label', entry.name);
  if (group.bandStart) row.classList.add('band-start');
  row.style.setProperty('--accent', entry.color);
  picture(row.querySelector('.face'), entry.face);
  const names = entry.name.split(' / ');
  names.forEach((name,i) => {
    const line = document.createElement('span');
    line.className = i < names.length - 1 ? 'stage-name' : 'name-part';
    line.textContent = name;
    row.querySelector('.name').append(line);
  });
  row.querySelector('.cards').append(...group.cards.map(card));
  return row;
}

async function renderList() {
  sheet.append(...groups.map(person));
  if (notice) {
    const foot = document.createElement('footer');
    foot.textContent = notice;
    sheet.append(foot);
  }
  await Promise.all(Array.from(document.images, img => img.decode()));
  await document.fonts.ready;
  for (const row of sheet.querySelectorAll('.inkrow')) {
    const width = row.getBoundingClientRect().width;
    const limit = row.closest('.skill').matches(':first-child') ? 45 : 49;
    if (width > limit) row.style.transform = 'scaleX(' + limit/width + ')';
  }
}

window.takiReady = window.__TAKI__.view === 'skill-table'
  ? import('./skill-table.js').then(module => module.render(sheet, window.__TAKI__))
  : renderList();
