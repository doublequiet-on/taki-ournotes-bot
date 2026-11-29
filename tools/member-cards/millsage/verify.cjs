const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {execFileSync} = require('node:child_process');
const render = require('../render.cjs');

const fontSelectors = {
  title: 'h1',
  japanese: '.jp',
  body: '.condition',
  skillNames: '.skillhead h3, .skillhead .kind',
  initialTotal: '.base-reading .initial-total',
  maxTotal: '.base-reading .total',
  maxValues: '.petal-reading .max-reading',
  fullValue: '.full-value',
  relation: '.relation-name',
};

async function renderedFonts(page) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('DOM.enable');
  await cdp.send('CSS.enable');
  const {root} = await cdp.send('DOM.getDocument');
  const report = {};
  for (const [key, selector] of Object.entries(fontSelectors)) {
    const {nodeIds} = await cdp.send('DOM.querySelectorAll', {nodeId: root.nodeId, selector});
    if (!nodeIds.length) continue;
    const counts = new Map();
    for (const nodeId of nodeIds) {
      const {fonts} = await cdp.send('CSS.getPlatformFontsForNode', {nodeId});
      assert(fonts.length && fonts.every(font => font.isCustomFont),
        `Unexpected fonts for ${selector}: ${JSON.stringify(fonts)}`);
      for (const {familyName, glyphCount} of fonts) {
        counts.set(familyName, (counts.get(familyName) || 0) + glyphCount);
      }
    }
    const expected = {title: 'Noto Serif SC', japanese: 'Noto Sans JP', body: 'Noto Sans SC',
      initialTotal: 'Roboto', maxTotal: 'Noto Serif SC', maxValues: 'Noto Serif SC', fullValue: 'Noto Serif SC'}[key];
    assert(!expected || [...counts.keys()].some(name => name.includes(expected)), `Missing ${expected}`);
    report[key] = Object.fromEntries(counts);
  }
  await cdp.detach();
  return report;
}

async function inspectLayout(page) {
  return page.evaluate(async () => {
    const sheet = document.querySelector('main');
    const panels = [...sheet.children];
    const escapes = (inner, outer) => inner.left < outer.left - 1 || inner.right > outer.right + 1
      || inner.top < outer.top - 1 || inner.bottom > outer.bottom + 1;
    const errors = [];
    for (const entry of sheet.querySelectorAll('.relations dd')) {
      const image = entry.querySelector('.piano-print img');
      if (!image || !image.naturalWidth || Math.abs(image.clientHeight -
          image.clientWidth * image.naturalHeight / image.naturalWidth) > 1) {
        errors.push('Piano print is missing or stretched');
      }
    }
    for (const table of sheet.querySelectorAll('.bonus-table')) {
      const centres = row => [...row.cells].slice(1).map(cell => {
        const r = cell.getBoundingClientRect();
        return r.left + r.width / 2;
      });
      const marks = centres(table.tHead.rows[0]);
      if (marks.length !== 5 || [...table.tBodies[0].rows].some(row =>
        centres(row).some((x, i) => Math.abs(x - marks[i]) > 1))) {
        errors.push('Piano bonus values do not align with awakening counts');
      }
    }
    const pane = sheet.querySelector('.window-glass');
    const sequences = [...pane.querySelectorAll('.sequence')];
    if (sequences.length) {
      const centres = row => [...row.children].map(cell => {
        const box = cell.getBoundingClientRect();
        return box.left + box.width / 2;
      });
      const columns = centres(sequences[0]);
      if (sheet.querySelector('#skill-heading .levels-label')?.textContent !== 'Lv.1 → 5' ||
          sequences.some(row => row.children.length !== 5 || centres(row).some((x, i) => Math.abs(x - columns[i]) > 1))) {
        errors.push('Skill levels are not aligned across rows');
      }
    }
    const paneBounds = pane.getBoundingClientRect();
    const style = getComputedStyle(pane);
    const readingBounds = {
      left: paneBounds.left + parseFloat(style.paddingLeft),
      right: paneBounds.right - parseFloat(style.paddingRight),
      top: paneBounds.top, bottom: paneBounds.bottom - parseFloat(style.paddingBottom),
    };
    const crown = sheet.querySelector('.window-crown');
    if (!crown.complete || !crown.naturalWidth || Math.abs(crown.getBoundingClientRect().bottom - paneBounds.top) > 1) {
      errors.push('Rose window crown is missing or detached from glazing');
    }
    function checkPane(rect, value) {
      if (escapes(rect, readingBounds)) errors.push('Outside the clear glass: ' + value);
    }
    const walker = document.createTreeWalker(pane, NodeFilter.SHOW_TEXT);
    const line = document.createRange();
    while (walker.nextNode()) {
      if (!walker.currentNode.textContent.trim()) continue;
      line.selectNodeContents(walker.currentNode);
      for (const rect of line.getClientRects()) checkPane(rect, walker.currentNode.textContent);
    }
    for (const icon of pane.querySelectorAll('img')) checkPane(icon.getBoundingClientRect(), 'skill icon');
    for (const panel of panels) {
      const outer = panel.getBoundingClientRect();
      const boxes = panel.querySelectorAll('figure, .portrait-frame, img, th, td, h1, h2, h3, .condition, .level, .relation-name, .relation-caption');
      for (const box of boxes) {
        if (escapes(box.getBoundingClientRect(), outer)) errors.push(box.textContent || box.className);
        if (box instanceof HTMLImageElement) continue;
        const range = document.createRange();
        range.selectNodeContents(box);
        for (const ink of range.getClientRects()) {
          if (escapes(ink, outer)) errors.push(box.textContent);
          if (box.matches('th, td, .level') && escapes(ink, box.getBoundingClientRect())) {
            errors.push(`Cell content overflows: ${box.textContent}`);
          }
        }
      }
    }
    const grid = sheet.getBoundingClientRect();
    const statPlate = sheet.querySelector('.numbers');
    const statBounds = statPlate.getBoundingClientRect();
    const glass = getComputedStyle(statPlate, '::after');
    const growth = sheet.querySelector('.cultivation');
    const studies = statPlate.querySelector('.stats');
    const petals = [...statPlate.querySelectorAll('.petal-reading')];
    const flower = studies.querySelector('.flower-art');
    if (!glass.borderImageSource.includes('stat-frame.svg') || !flower || petals.length !== 3
        || !studies.contains(growth)) {
      throw Error('Expected one flower carrying three petal readings and the cultivation values');
    }
    for (const box of statPlate.querySelectorAll('header, h2, .lily-readings, text, span, b, strong')) {
      if (escapes(box.getBoundingClientRect(), statBounds)) errors.push('Outside glass: ' + box.textContent);
    }
    const surfaces = [...flower.querySelectorAll('use[data-surface]')];
    const drawing = new DOMParser().parseFromString(await (await fetch('/millsage/lily-field.svg')).text(), 'image/svg+xml');
    const pen = document.createElement('canvas').getContext('2d');
    const faces = surfaces.map(surface => {
      const name = surface.href.baseVal.split('#paint-')[1];
      const outline = drawing.getElementById('face-' + name);
      const pose = surface.transform.baseVal.consolidate().matrix;
      const face = new Path2D();
      face.addPath(new Path2D(outline.getAttribute('d')), pose);
      const bounds = flower.viewBox.baseVal;
      const perimeter = outline.getTotalLength();
      for (let length = 0; length < perimeter; length += .75) {
        const tip = outline.getPointAtLength(length).matrixTransform(pose);
        if (tip.x < bounds.x || tip.y < bounds.y || tip.x > bounds.x + bounds.width || tip.y > bounds.y + bounds.height) {
          errors.push('Cropped petal: ' + name);
          break;
        }
      }
      return [surface.dataset.surface, face];
    }).reverse();
    const visibleFace = (x, y) => faces.find(([, path]) => pen.isPointInPath(path, x, y))?.[0];
    const inscriptions = [...studies.querySelectorAll('[data-petal]')].map(group => group.dataset.petal);
    if (new Set(inscriptions).size !== 6 || inscriptions.length !== faces.length) {
      throw Error('Expected one inscription for each of six petals');
    }
    const occupied = [];
    for (const label of studies.querySelectorAll('svg text')) {
      const style = getComputedStyle(label);
      pen.font = [style.fontWeight, style.fontSize, style.fontFamily].join(' ');
      const ink = pen.measureText(label.textContent);
      const origin = label.getStartPositionOfChar(0);
      const box = label.getBBox();
      const area = {left: box.x, right: box.x + box.width, top: origin.y - ink.actualBoundingBoxAscent,
        bottom: origin.y + ink.actualBoundingBoxDescent, value: label.textContent};
      if (label.closest('.base-reading')) {
        if (label.getRotationOfChar(0) !== 0) errors.push('Tilted base value: ' + label.textContent);
        for (let i = 0; i < label.getNumberOfChars(); i++) {
          const rect = label.getExtentOfChar(i);
          for (const x of [rect.x, rect.x + rect.width]) {
            if (visibleFace(x, rect.y) || visibleFace(x, rect.y + rect.height)) {
              errors.push('Stem lettering touches a petal: ' + label.textContent);
              break;
            }
          }
        }
      }
      for (const other of occupied) {
        if (area.left < other.right && other.left < area.right && area.top < other.bottom && other.top < area.bottom) {
          errors.push('Overlapping inscriptions: ' + area.value + ' / ' + other.value);
        }
      }
      occupied.push(area);
      const petal = label.closest('[data-petal]');
      if (petal) {
        const columns = [area.left + 1, area.right - 1];
        const rows = [area.top + 1, area.bottom - 1];
        if (!rows.every(y => columns.every(x => visibleFace(x, y) === petal.dataset.petal))) {
          errors.push('Inscription outside ' + petal.dataset.petal + ': ' + area.value);
        }
      }
    }
    const portrait = sheet.querySelector('.portrait');
    const frame = portrait.parentElement;
    const bounds = frame.getBoundingClientRect();
    const frameImage = getComputedStyle(frame, '::after').backgroundImage;
    const closeup = portrait.getBoundingClientRect();
    const illustration = sheet.querySelector('.plate-illustration');
    const illustrations = [getComputedStyle(sheet).backgroundImage, getComputedStyle(illustration).backgroundImage]
      .flatMap(value => [...value.matchAll(/url\("([^"]+)"\)/g)].map(match => new URL(match[1]).pathname));
    if (illustration.getBoundingClientRect().top < sheet.querySelector('.base-reading').getBoundingClientRect().bottom - 1) {
      errors.push('Foreground illustration overlaps the base totals');
    }
    const ratio = portrait.naturalWidth / portrait.naturalHeight;
    if (!frameImage.includes('frame-') || escapes(closeup, bounds) || Math.abs(ratio - .75) > .002) {
      errors.push('Portrait and rarity frame do not share a 3:4 mount');
    }
    const flags = [...frame.querySelectorAll('.corner')];
    if (flags.length !== 3 || flags.some(flag => escapes(flag.getBoundingClientRect(), bounds))) {
      errors.push('Attribute, rarity or band badge overflows the frame');
    }
    return {
      dpr: devicePixelRatio,
      size: [grid.width, grid.height],
      folds: panels.map(panel => Math.round(panel.getBoundingClientRect().width)),
      portrait: [portrait.naturalWidth, portrait.naturalHeight],
      illustrations,
      frame: frameImage,
      stats: sheet.querySelector('.full-value').textContent,
      baseValues: petals.map(petal => [...petal.querySelectorAll('.initial-reading,.max-reading')]
        .map(reading => reading.textContent)),
      baseTotals: [...studies.querySelectorAll('.initial-total,.total')].map(el => el.textContent),
      gains: [...growth.querySelectorAll('.gain-value')].map(el => el.textContent),
      skills: [...sheet.querySelectorAll('.skills article')].map(article => ({
        title: article.querySelector('h3').textContent,
        rows: [...article.querySelectorAll('.sequence')].map(row =>
          [...row.children].map(cell => cell.textContent)),
      })),
      relations: [...sheet.querySelectorAll('.relation-caption')].map(el => el.textContent),
      eventBonuses: [...sheet.querySelectorAll('.bonus-table')].map(table =>
        [...table.tBodies[0].rows].map(row => [...row.cells].slice(1).map(cell => cell.textContent))),
      errors,
    };
  });
}

async function verify() {
  const root = path.resolve(__dirname, '..');
  const out = path.join(root, 'out');
  const result = [];
  for (const id of [16, 65, 71]) {
    const output = path.join(out, `millsage-${id}-3x.png`);
    let proof;
    await render(path.join(root, 'examples', `card-${id}.json`), output, undefined, async (page, card) => {
      const ensemble = page.locator('.ensemble');
      const member = ['hotaru', 'natsume', 'nagi', 'mahoro', 'houka'][card.characterId - 16];
      assert.equal(await ensemble.getAttribute('src'), '/millsage/ensemble.svg#' + member);
      const drawingBox = await ensemble.boundingBox();
      const nameBox = await page.locator('.member-line').boundingBox();
      assert(drawingBox.x >= nameBox.x + nameBox.width && drawingBox.width >= 140);
      if (id === 65) {
        const study = await page.context().browser().newPage({viewport: {width: 1120, height: 700}, deviceScaleFactor: 1.5});
        try {
          const source = pathToFileURL(path.join(__dirname, 'ensemble.svg')).href;
          for (const name of ['hotaru', 'natsume', 'nagi', 'mahoro', 'houka']) {
            await study.goto(source + '#' + name);
            const selected = await study.evaluate(() => [...document.querySelectorAll('.seat')]
              .filter(seat => getComputedStyle(seat).opacity === '1').map(seat => seat.id));
            assert.deepEqual(selected, [name]);
          }
        } finally {
          await study.close();
        }
        await page.locator('.ensemble-heading').screenshot({path: path.join(out, 'millsage-65-instruments.png')});
      }
      const layout = await inspectLayout(page);
      assert.equal(layout.dpr, 3);
      assert.deepEqual(layout.errors, []);
      assert.deepEqual(layout.illustrations, ['/millsage/lily-field.svg', '/millsage/window-light.svg']);
      assert.equal(layout.folds.length, id === 16 ? 2 : 3);
      assert.equal(layout.relations.length, card.relations.events.length + card.relations.gachas.length);
      assert.deepEqual(layout.eventBonuses, card.relations.events.filter(event => event.cardBonuses)
        .map(event => event.cardBonuses.rows.map(row => row.values.map(v => `+${v}%`))));
      assert.equal(layout.stats, new Intl.NumberFormat('en-US').format(card.cultivation.total));
      assert.deepEqual(layout.baseValues, card.stats.map(stat =>
        [stat.initial, stat.max].map(value => value.toLocaleString('en-US'))));
      assert.deepEqual(layout.baseTotals, ['initial', 'max'].map(key =>
        card.stats.reduce((sum, stat) => sum + stat[key], 0).toLocaleString('en-US')));
      assert.deepEqual(layout.gains, [card.cultivation.trainingBonus, card.cultivation.awakeningBonus]
        .map(value => '+' + value.toLocaleString('en-US')));
      assert.deepEqual(layout.skills.map(skill => skill.rows), card.skills.map(skill =>
        skill.clauses.filter(clause => clause.values?.length).map(clause => clause.values)));
      if (layout.relations.length) {
        const stand = await page.locator('.relations').boundingBox();
        await page.screenshot({path: path.join(out, `millsage-${id}-piano.png`), clip: {
          x: stand.x - 4, y: stand.y - 4, width: stand.width + 9, height: stand.height + 14,
        }});
      }
      if (id === 65) {
        const program = await page.locator('.events dd').first().boundingBox();
        await page.screenshot({path: path.join(out, 'millsage-65-event-program.png'), clip: {
          x: program.x - 3, y: program.y - 3, width: program.width + 6, height: program.height + 7,
        }});
        const skillBox = await page.locator('.church-window').boundingBox();
        await page.screenshot({path: path.join(out, 'millsage-65-church-window.png'), clip: {
          x: skillBox.x - 18, y: skillBox.y - 3, width: skillBox.width + 22, height: skillBox.height + 7,
        }});
        const box = await page.locator('.numbers').boundingBox();
        await page.screenshot({path: path.join(out, 'millsage-65-glass-detail.png'), clip: {
          x: box.x - 6, y: box.y - 6, width: box.width + 12, height: box.height + 12,
        }});
      }
      proof = {id, browser: page.context().browser().version(), ...layout, fonts: await renderedFonts(page)};
    });
    const png = fs.readFileSync(output);
    proof.png = [png.readUInt32BE(16), png.readUInt32BE(20)];
    assert.equal(proof.png[0], proof.size[0] * 3);
    assert(Math.abs(proof.png[1] - proof.size[1] * 3) < 3);
    if (id === 16 || id === 65) {
      const preview = path.join(out, `millsage-${id}-390.png`);
      const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
      execFileSync(python, ['-B', path.join(__dirname, 'phone_preview.py'), output, preview]);
      assert.equal(fs.readFileSync(preview).readUInt32BE(16), 390);
    }
    result.push(proof);
  }
  fs.writeFileSync(path.join(out, 'verification.json'), JSON.stringify(result, null, 2) + '\n');
}

verify().catch(error => { console.error(error); process.exitCode = 1; });
