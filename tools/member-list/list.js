import {html, render} from 'lit';
import {cardTile} from 'pinned/shared/card-tile';
import {tileMedia} from 'pinned/ui/tile';
import {LazyImages} from 'pinned/ui/lazy-images';

const {cards, people, command} = window.listInput;
const attributes = {1: ['Red', '红色'], 2: ['Blue', '蓝色'], 3: ['Green', '绿色'],
  4: ['Yellow', '黄色'], 5: ['Purple', '紫色']};
const media = name => '/media/' + encodeURIComponent(name);
const frameUrl = rarity => media('frame-' + rarity + '.png');

function formatReading(raw) {
  const match = /^([+-]?\d+(?:\.\d+)?)(%|pt)$/i.exec(String(raw).trim());
  if (!match) return raw;
  return html`${match[1]}<span class="unit">${match[2]}</span>`;
}

function badge(icon, label, value) {
  return html`<span class="skill"><img src=${media(icon)} alt=${label}>
    <span class="number"><b>${formatReading(value)}</b></span></span>`;
}

function card(id) {
  const entry = cards[id];
  const [attribute, label] = attributes[entry.color];
  const tile = cardTile({kind: 'member', title: '', subtitle: '', label: '成员卡 ID ' + id,
    image: media(entry.art), attributeIcon: media('attr-' + attribute + '.png'),
    attributeLabel: label, rarityIcon: '', rarityLabel: ''});
  return html`<article data-card=${id}>
    <div class="art" style=${'--frame:url(' + frameUrl(entry.rarity) + ')'}>
      ${tileMedia(tile)}
    </div>
    <div class="skill-strip">
      ${badge(entry.leaderIcon, '队长技能', entry.leader + '%')}
      ${badge(entry.scoreIcon, '演出技能', entry.score + '%')}
      ${badge(entry.gekIcon, '激奏技能', entry.gek)}
    </div>
    <div class="copy"><strong><span class="prefix">ID</span> ${id}</strong></div>
  </article>`;
}

function person(entry, index) {
  const names = entry.name.split(' / ');
  const bandStart = index && people[index - 1].band !== entry.band;
  return html`<section class=${bandStart ? 'band-start' : ''} style=${'--accent:' + entry.color} aria-label=${entry.name}>
    <div class="who"><img src=${media(entry.face)} alt=""><b>${names.map((name, i) =>
      html`<span class=${i < names.length - 1 ? 'stage-name' : 'name-part'}>${name}</span>`)}</b></div>
    <div class="cards">${entry.ids.map(card)}</div>
  </section>`;
}

render(html`<main id="sheet" aria-label=${command}><div class="board">${people.map(person)}</div></main>`, document.querySelector('#root'));
const loader = new LazyImages();
for (const image of document.querySelectorAll('img[data-src]')) loader.load(image);
window.listReady = (async () => {
  // CSS backgrounds are absent from document.images. Decode each displayed frame before capture.
  const rarities = new Set(people.flatMap(person => person.ids.map(id => cards[id].rarity)));
  const frames = [...rarities].map(rarity => {
    const image = new Image();
    image.src = frameUrl(rarity);
    return image;
  });
  await Promise.all([...document.images, ...frames].map(async image => {
    try {
      await image.decode();
    } catch {
      const file = decodeURIComponent(new URL(image.currentSrc || image.src).pathname);
      throw Error('无法解码图片 ' + file);
    }
  }));
  await document.fonts.ready;
  await document.fonts.load('600 16px "Roboto Variable"', '0123456789+%pt');
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
})();
