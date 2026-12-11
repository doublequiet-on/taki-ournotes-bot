import {html, render} from 'lit';
import {cardTile} from 'pinned/shared/card-tile';
import {tileMedia} from 'pinned/ui/tile';
import {LazyImages} from 'pinned/ui/lazy-images';

function formatName(fullName) {
  const parts = fullName.split(' / ');
  if (parts.length === 1) return html`<span class="name-part">${parts[0]}</span>`;
  return parts.map((part, i) => i < parts.length - 1
    ? html`<span class="stage-name">${part}<span class="name-sep"> / </span></span>`
    : html`<span class="name-part">${part}</span>`);
}

function formatReading(raw) {
  const text = String(raw).trim();
  const match = /^(上限|最多)?([+-]?\d+(?:\.\d+)?)(%|秒|次| LIFE)$/i.exec(text);
  if (!match) return text.replace(/([\u3400-\u9fff])(?=\d)|(\d)(?=[\u3400-\u9fff])/gu, '$&\u200a');
  const [, lead, value, unit] = match;
  const leadSep = lead ? '\u200a' : '';
  const unitSep = /^[\u3400-\u9fff]/.test(unit) ? '\u200a' : '';
  return html`${lead ? html`<span class="unit">${lead}${leadSep}</span>` : ''}${value}<span class="unit">${unitSep}${unit}</span>`;
}

function portraitGroup(people) {
  const ordered = [...people].sort((a, b) => a.band - b.band || a.id - b.id);
  const long = ordered.some(person => person.name.zh.length > 4);
  if (ordered.length > 1) {
    return html`<div class=${'party roster names ' + (ordered.length === 2 ? 'duo' : 'many') + (long ? ' long' : '')}>${ordered.map(person =>
      html`<div><img alt="" src=${person.face}><b>${formatName(person.name.zh)}</b></div>`)}</div>`;
  }
  return html`<div class="party single"><div class="faces">${ordered.map(person =>
    html`<img alt="" src=${person.face}>`)}</div>
    <div class="names">${ordered.map(person => html`<b>${formatName(person.name.zh)}</b>`)}</div></div>`;
}

function tile({record, display: d}) {
  const attr = [null, 'Red', 'Blue', 'Green', 'Yellow', 'Purple'][record.card_type];
  const media = cardTile({kind: 'support', image: record.thumbnail_url, title: d.title, label: d.title,
    subtitle: '', attributeIcon: '/media/attr-' + attr + '.png', attributeLabel: d.attribute,
    rarityIcon: '', rarityLabel: ''});
  return html`<article data-id=${record.id}>
    <div class="art" style=${'--frame:url(/frames/' + d.rarity + '.png)'}>${tileMedia(media)}</div>
    <div class="skill-strip support-badges">
      ${d.skills.map(skill => html`<span class="skill"><img src=${skill.icon} alt=${skill.kind === 'supportSkill' ? '支援' : '激奏支援'}><b>${formatReading(skill.reading)}</b></span>`)}
    </div>
    <div class="copy"><strong><span class="prefix">ID</span> ${record.id}</strong></div>
  </article>`;
}

function entry(group, index) {
  const {record, display: d} = group[0];
  const first = d.people[0];
  const mixed = d.people.some(person => person.band !== first.band);
  let accent = window.themes.band[first.band];
  if (mixed) accent = '#9FFDE3'; // Mint at the top-right corner of the EX frame.
  if (d.people.length === 1) accent = window.themes.character[first.id];
  const previous = index && window.groups[index - 1][0].display.people;
  const bandStart = previous && (previous[0].band !== first.band || previous.some(p => p.band !== previous[0].band) !== mixed);
  return html`<section class=${(mixed ? 'mixed ' : '') + (bandStart ? 'band-start' : '')} style=${'--accent:' + accent} data-id=${record.id}>
    <div class="identity">${portraitGroup(d.people)}
      <div class="tile-column">${group.map(tile)}</div></div>
    </section>`;
}

render(html`<main id="sheet" class="member-rows"><div class="board">${window.groups.map(entry)}</div></main>`, document.body);
const lazy = new LazyImages();
for (const img of document.querySelectorAll('img[data-src]')) lazy.load(img);
