'use strict';
const {groups, locale, notice} = window.__TAKI__;
const sheet = document.getElementById('sheet');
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

function badge({icon, label, reading:raw}) {
  const [,value,unit] = /^([+-]?\d+(?:\.\d+)?)(%|pt)?$/.exec(raw) || [null, raw];
  const skill = clone('reading');
  picture(skill.querySelector('img'), icon, label);
  const reading = skill.querySelector('b');
  if (unit === '%' && value.length === 3) skill.classList.add('three-digits');
  if (unit === '%' && value.length > 3) skill.classList.add('wide-value');
  if (!unit && value.endsWith('1')) {
    const ink = document.createElement('span');
    ink.className = 'ends-one';
    ink.textContent = value;
    reading.append(ink);
  } else reading.textContent = value;
  skill.querySelector('.unit').textContent = unit ?? '';
  return skill;
}

function card(entry) {
  const node = clone('member');
  node.dataset.card = entry.id;
  picture(node.querySelector('.tile__media'), entry.art, '—');
  picture(node.querySelector('.frame'), entry.rarity && 'media/frame-' + entry.rarity + '.png');
  picture(node.querySelector('.tile__mark'), entry.attribute && 'media/attr-' + entry.attribute + '.png');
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

sheet.append(...groups.map(person));
if (notice) {
  const foot = document.createElement('footer');
  foot.textContent = notice;
  sheet.append(foot);
}

window.takiReady = (async () => {
  await Promise.all(Array.from(document.images, img => img.decode()));
  await document.fonts.ready;
  // Leave the approved tracks untouched unless a longer reading overruns one.
  for (const node of sheet.querySelectorAll('.number')) {
    const width = node.parentElement.clientWidth;
    const ink = Array.from(node.children, el => el.offsetWidth).reduce((a,b) => a+b);
    if (ink > width) node.style.transform = 'scaleX(' + (width-2)/ink + ')';
  }
})();
