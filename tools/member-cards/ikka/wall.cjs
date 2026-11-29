module.exports = async function arrangeWall(page, card) {
  await page.evaluate(() => {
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
    await page.addStyleTag({url:'/ikka/'+name+'.css'});
  }
  for (const file of ['matte-paint','cover-colour-throw','like-cover-floor']) {
    await page.addScriptTag({url:'/type-study/'+file+'.js'});
  }
  await page.evaluate(async id => {
    await document.fonts.ready;
    await fitFolds();
    await drawCoverFloor(id, true, 'diagonal', 'hallway-ink-edge', false);
  },card.id);
  return page.locator('.live-wall');
};
