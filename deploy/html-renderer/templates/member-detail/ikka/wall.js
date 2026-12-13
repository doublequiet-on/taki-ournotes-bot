import { loadStyle, loadScript, apply } from '../resources.js'

function arrangeCalendar() {
  for (const table of document.querySelectorAll('.bonus-table')) {
    const columns = document.createElement('colgroup');
    for (const cell of table.tHead.rows[0].cells) columns.append(document.createElement('col'));
    table.tHead.before(columns);
    for (const row of table.rows) {
      const label = row.cells[0];
      if (['觉醒次数', '其中专属'].includes(label.textContent)) {
        const text = label.textContent;
        label.replaceChildren(text.slice(0,2), document.createElement('br'), text.slice(2));
      }
    }
    table.classList.add('rank-columns');
    if ([...table.querySelectorAll('tbody td')].some(cell => cell.textContent.includes('.'))) {
      table.classList.add('decimal-ranks');
    }
  }

  const pool = document.querySelector('.relations:not(:has(.events)) .gachas:not(.pool-list)');
  const figure = pool?.querySelector('.pool-photo');
  if (!figure) return;
  const caption = pool.querySelector('.relation-caption');
  caption.append(figure.querySelector('.relation-id'));
  figure.querySelector('figcaption').remove();
  pool.classList.add('single-pool');
}

export default async function arrangeWall(card) {
  await apply(() => {
    const main = document.querySelector('main');
    const wall = document.createElement('div');
    wall.className = 'wall-study live-wall';
    Object.assign(wall.dataset, {floor:'like', edition:'press', groupedStats:'', accent:'cover-paint', mattePaint:'', rehearsalNotes:''});
    main.before(wall);
    wall.append(main);
    main.querySelector('.stats tfoot th').textContent = '基础综合力';
    const relation = main.querySelector('.relation-page');
    if (relation) {
      const table = document.createElement('div');
      table.className = 'family-table with-rug print-on-wall table-only chair-perspective';
      table.setAttribute('aria-hidden','true');
      wall.append(table);
    }
    const strip = document.createElement('span');
    strip.className = 'lower-corner-tape';
    main.querySelector('.ikka-setlist')?.append(strip);
  });
  for (const name of ['jade-ink','orange-marks','charcoal-title','calendar-black','ledger-black','skills-black','family-table','corner-tape','wall']) {
    await loadStyle('/member-detail/ikka/'+name+'.css');
  }
  for (const file of ['matte-paint','cover-colour-throw','like-cover-floor']) {
    await loadScript('/member-detail/type-study/'+file+'.js');
  }
  await apply(async id => {
    await document.fonts.ready;
    await fitFolds();
    const wall = document.querySelector('.live-wall');
    const underSetlist = wall.getBoundingClientRect().bottom -
      wall.querySelector('.ikka-setlist').getBoundingClientRect().bottom;
    if (underSetlist < 82) wall.classList.add('pencil-trim');
    await drawCoverFloor(id, true, 'diagonal', false, false);
  },card.id);
  await apply(arrangeCalendar);
  return document.querySelector('.live-wall');
};
