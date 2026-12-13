'use strict';

const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright-core');
const {normalizeCard} = require('./schema.cjs');
const {renderDocument} = require('./layout.cjs');

const ROOT = __dirname;
const ART_DIR = path.join(ROOT, 'art');
const LOCAL_CACHE_DIR = path.join(ROOT, '.cache');

const MIME_TYPES = {
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.otf': 'font/otf',
  '.ttf': 'font/ttf',
  '.woff2': 'font/woff2',
};

const ORIGIN = 'http://preview.invalid';

function safeResolve(baseDir, parts) {
  if (!parts.length || parts.some(p => !p || p === '..' || p.includes('\\') || p.includes('/'))) return null;
  const resolved = path.resolve(baseDir, ...parts);
  const prefix = baseDir.endsWith(path.sep) ? baseDir : baseDir + path.sep;
  if (!resolved.startsWith(prefix)) return null;
  return resolved;
}

function resolveMedia(filename, extraMediaDirs) {
  const dirs = [...extraMediaDirs, LOCAL_CACHE_DIR];
  for (const dir of dirs) {
    const candidate = safeResolve(dir, [filename]);
    if (candidate && fs.statSync(candidate, {throwIfNoEntry: false})?.isFile()) return candidate;
  }
  return null;
}

function handleRoute(route, html, card, extraMediaDirs) {
  const url = new URL(route.request().url());
  if (url.origin !== ORIGIN) return route.abort();
  if (url.pathname === '/') {
    return route.fulfill({contentType: 'text/html; charset=utf-8', body: html});
  }
  if (url.pathname === '/fonts.css') {
    return route.fulfill({path: path.join(ROOT, 'fonts.css'), contentType: MIME_TYPES['.css']});
  }

  const decodedParts = url.pathname.split('/').slice(1).map(p => {
    try { return decodeURIComponent(p); } catch { return ''; }
  });
  const [group, ...rest] = decodedParts;
  let filePath = null;

  if (group === 'themes') {
    filePath = safeResolve(path.join(ROOT, 'themes'), rest);
  } else if (group === 'fonts') {
    filePath = safeResolve(path.join(LOCAL_CACHE_DIR, 'fonts'), rest);
  } else if (group === 'fontsource') {
    filePath = safeResolve(path.join(ROOT, 'node_modules', '@fontsource-variable'), rest);
  } else if (group === 'media' && rest.length === 1) {
    filePath = resolveMedia(rest[0], extraMediaDirs);
  } else if (['ave', 'millsage', 'ikka', 'type-study'].includes(group)) {
    filePath = safeResolve(path.join(ART_DIR, group), rest);
  }

  const ext = filePath ? path.extname(filePath).toLowerCase() : '';
  const contentType = MIME_TYPES[ext];
  if (!filePath || !contentType || !fs.statSync(filePath, {throwIfNoEntry: false})?.isFile()) {
    return route.fulfill({status: 404, body: ''});
  }

  // PR #281 Ikka SVG treatment: orange wax-pencil circles + angled risograph iris ink + support-spread top paint placement.
  if (card.bandId === 5 && group === 'type-study' && ext === '.svg' && path.basename(filePath) === 'mv-shapes.svg') {
    let svgText = fs.readFileSync(filePath, 'utf8');
    // Keep the diagonal paint clear of the wordmark and member names.
    svgText = svgText
      .replace(
        'transform="translate(221 -28) rotate(-9) scale(1.14 .98)"',
        'transform="translate(476 -26) rotate(-6) scale(.84 .80)"'
      )
      .replace(
        'transform="translate(31 38) rotate(-8) scale(2.08 1.90)"',
        'transform="translate(31 76) rotate(-8) scale(2.08 1.90)"'
      );
    return route.fulfill({contentType, body: svgText});
  }
  if (card.bandId === 5 && group === 'ikka' && ext === '.svg') {
    const base = path.basename(filePath);
    let svgText = fs.readFileSync(filePath, 'utf8');
    if (base === 'setlist-circle.svg' || base === 'setlist-marks.svg') {
      svgText = svgText.replaceAll('#367456', '#d86128').replaceAll('#d8e9d0', '#ffe0b6');
      return route.fulfill({contentType, body: svgText});
    }
    if (base === 'setlist-tape.svg') {
      svgText = svgText.replace('<svg ', '<svg data-light="angled" ');
    }
    const irisInk = require(path.join(ART_DIR, 'type-study', 'iris-ink.cjs'));
    return route.fulfill({contentType, body: irisInk(svgText, true)});
  }

  return route.fulfill({path: filePath, contentType});
}

async function inspectPrintedFonts(page) {
  const session = await page.context().newCDPSession(page);
  try {
    await session.send('DOM.enable');
    await session.send('CSS.enable');
    const {root} = await session.send('DOM.getDocument');
    const {nodeIds} = await session.send('DOM.querySelectorAll', {nodeId: root.nodeId, selector: 'main *'});
    const allFonts = new Set();
    const systemFonts = new Set();
    for (const nodeId of nodeIds) {
      const {fonts} = await session.send('CSS.getPlatformFontsForNode', {nodeId});
      for (const f of fonts) {
        if (f.glyphCount > 0) {
          const name = f.postScriptName || f.familyName;
          allFonts.add(name);
          if (!f.isCustomFont) systemFonts.add(name);
        }
      }
    }
    return {allFonts: [...allFonts].sort(), systemFonts: [...systemFonts].sort()};
  } finally {
    await session.detach();
  }
}

async function renderSupportCard(inputPath, outputPath, options = {}) {
  const raw = JSON.parse(fs.readFileSync(inputPath, 'utf8'));
  const card = normalizeCard(raw);
  const html = renderDocument(card);
  const extraMediaDirs = options.mediaDir ? [path.resolve(options.mediaDir)] : [];

  const browser = await chromium.launch({
    executablePath: process.env.BROWSER_PATH || undefined,
    headless: true,
  });

  try {
    const page = await browser.newPage({
      viewport: {width: 1120, height: 1100},
      deviceScaleFactor: 3,
      locale: 'zh-CN',
    });
    const missing = [];
    const pageErrors = [];
    const forbiddenAssets = [];
    const FORBIDDEN_ASSETS = [
      'ensemble.svg',
      'piano-desk.svg',
      'ebony-key.svg',
      'instrument-illustration.svg',
      'dining-room.svg',
      'calendar-hanger.svg',
      'lancet-head.svg',
      'family-table.svg',
      'lily-specimen.svg',
      'rehearsal-stationery.svg',
      'grisaille.svg',
      'ledger-paper.svg',
    ];
    page.on('pageerror', err => pageErrors.push(err.message));
    page.on('response', res => {
      const urlStr = res.url();
      if (res.status() >= 400 && !urlStr.endsWith('/favicon.ico')) {
        missing.push(`${res.status()} ${urlStr}`);
      }
      if ((card.bandId === 4 || card.bandId === 5) && FORBIDDEN_ASSETS.some(f => urlStr.includes(f))) {
        forbiddenAssets.push(urlStr);
      }
    });

    await page.route('**/*', route => handleRoute(route, html, card, extraMediaDirs));
    await page.goto(`${ORIGIN}/`, {waitUntil: 'load'});

    await page.evaluate(async requiredFonts => {
      await Promise.all([...document.images].map(async img => {
        try {
          await img.decode();
        } catch {
          throw new Error(`Image failed to decode: ${img.src}`);
        }
      }));
      await document.fonts.ready;
      for (const family of requiredFonts) {
        const faces = [...document.fonts].filter(f => f.family.replace(/["']/g, '') === family);
        if (!faces.length) throw new Error('Missing font family: ' + family);
        await Promise.all(faces.map(f => f.load()));
      }
      await document.fonts.ready;
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    }, card.band.requiredFonts);

    // Place the spine and floor against the final text geometry.
    if (card.bandId === 2) {
      await page.evaluate(() => {
        const book = document.querySelector('.ave-book');
        const right = document.querySelector('main .leaf.right');
        const fold = document.querySelector('.ave-fold');
        if (book && right && fold) {
          fold.style.left = `${Math.round(right.getBoundingClientRect().left - book.getBoundingClientRect().left)}px`;
        }
      });
    } else if (card.bandId === 5) {
      // The floor is painted after font loading so the ink can avoid each line of text.
      for (const file of ['matte-paint', 'cover-colour-throw', 'like-cover-floor']) {
        await page.addScriptTag({url: `/type-study/${file}.js`});
      }
      await page.evaluate(async cardId => {
        await drawCoverFloor(cardId, true, 'diagonal', false, false);
      }, Number(card.id) || 72);
    }

    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));

    if (missing.length) throw new Error(`Missing assets: ${missing.join(', ')}`);
    if (pageErrors.length) throw new Error(`Page errors: ${pageErrors.join('; ')}`);
    if (forbiddenAssets.length) throw new Error(`Forbidden instrument/old asset requested: ${forbiddenAssets.join(', ')}`);

    const fontCheck = await inspectPrintedFonts(page);
    if (fontCheck.systemFonts.length && !options.allowSystemFonts) {
      throw new Error(`Unexpected system font fallback: ${fontCheck.systemFonts.join(', ')}`);
    }

    const targetSelector = card.bandId === 2
      ? '.ave-stage'
      : card.bandId === 4
        ? '.millsage-stage'
        : '.ikka-wall';
    const target = page.locator(targetSelector);

    const metrics = await page.evaluate(sel => {
      const stage = document.querySelector(sel);
      const main = document.querySelector('main.foldsheet');
      const left = main.querySelector('.leaf.left');
      const right = main.querySelector('.leaf.right');
      const stageRect = stage.getBoundingClientRect();
      const leftRect = left.getBoundingClientRect();
      const rightRect = right.getBoundingClientRect();

      const lastBottom = el => {
        const kids = [...el.children];
        return kids.length ? Math.max(...kids.map(k => k.getBoundingClientRect().bottom)) : el.getBoundingClientRect().top;
      };
      const leftContentH = Math.round(lastBottom(left) - leftRect.top);
      const rightContentH = Math.round(lastBottom(right) - rightRect.top);
      const unusedLeft = Math.max(0, Math.round(leftRect.bottom - lastBottom(left)));
      const unusedRight = Math.max(0, Math.round(rightRect.bottom - lastBottom(right)));

      const clipped = [];
      const checkSel = '.meta-row,.meta-traits,.gacha-meta,.gacha-role,.ticket-stub,h1,h2,h3,th,td,.members-line,.skill-head,.skill-copy,.event-info,.gacha-caption,.tier-table,.stats-table,.growth-table,.bonus-table';
      for (const el of main.querySelectorAll(checkSel)) {
        if (el.scrollWidth > el.clientWidth + 1.5) {
          clipped.push(`${el.tagName.toLowerCase()}.${[...el.classList].join('.')}: ${el.textContent.trim().slice(0, 40)} (${el.scrollWidth}>${el.clientWidth})`);
        }
      }
      for (const cardEl of main.querySelectorAll('.skill-card')) {
        const cr = cardEl.getBoundingClientRect();
        for (const child of cardEl.children) {
          const r = child.getBoundingClientRect();
          if (r.right > cr.right + 1 || r.left < cr.left - 1) {
            clipped.push(`skill-child ${child.className}: [${Math.round(r.left)},${Math.round(r.right)}] outside [${Math.round(cr.left)},${Math.round(cr.right)}]`);
          }
        }
      }
      const metadata = '.card-id,.category-badge,.release-date,.gacha-meta .rel-id,.gacha-role,.ticket-stub > *';
      for (const el of main.querySelectorAll(metadata)) {
        const style = getComputedStyle(el);
        if (style.whiteSpace !== 'nowrap' || style.backgroundColor !== 'rgba(0, 0, 0, 0)' ||
            style.backgroundImage !== 'none' || style.borderWidth !== '0px' || style.borderRadius !== '0px') {
          throw new Error('Expected unboxed, unbroken metadata: ' + el.textContent);
        }
      }
      for (const group of main.querySelectorAll('.meta-traits,.gacha-meta')) {
        if (getComputedStyle(group).columnGap !== '10px') throw new Error('Metadata gap: ' + group.textContent);
      }
      const outside = [];
      for (const el of main.querySelectorAll('.skill-card, .event-entry, .gacha-entry, .left-tables, .support-art')) {
        const r = el.getBoundingClientRect();
        if (r.right > stageRect.right + 1 || r.left < stageRect.left - 1) {
          outside.push(`${el.className}: [${Math.round(r.left)},${Math.round(r.right)}] outside [${Math.round(stageRect.left)},${Math.round(stageRect.right)}]`);
        }
      }
      const fontMin = (() => {
        let minPx = Infinity;
        let minText = '';
        for (const el of main.querySelectorAll('*')) {
          if (el.closest('[aria-hidden="true"]')) continue;
          const directText = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join('');
          if (!directText) continue;
          const style = getComputedStyle(el);
          if (style.display === 'none' || style.visibility === 'hidden') continue;
          if (el.getBoundingClientRect().width <= 1 && el.getBoundingClientRect().height <= 1) continue;
          const fs = parseFloat(style.fontSize);
          if (fs > 0 && fs < minPx) {
            minPx = fs;
            minText = directText.slice(0, 24);
          }
        }
        return {minPx: Number(minPx.toFixed(1)), sample: minText};
      })();

      // Alignment telemetry: verify left/right outer rails, Skill 1 vs Skill 2 Lv column X alignment, and Event vs Gacha caption X alignment.
      const spreadDrift = els => {
        if (els.length < 2) return 0;
        const rects = els.map(e => e.getBoundingClientRect());
        const dL = Math.max(...rects.map(r => r.left)) - Math.min(...rects.map(r => r.left));
        const dR = Math.max(...rects.map(r => r.right)) - Math.min(...rects.map(r => r.right));
        return Number(Math.max(dL, dR).toFixed(1));
      };
      const leftRailDrift = spreadDrift([...left.querySelectorAll(':scope > .identity-head, :scope > .hero-mount, :scope > .title-block, :scope > .left-tables')]);
      const rightRailEls = [
        ...right.querySelectorAll('.church-window, .ikka-setlist, .ikka-memo, .event-entry.glass-pane, main[data-band-id="4"] .gacha-entry, main[data-band-id="2"] .skill-card, main[data-band-id="2"] .event-entry, main[data-band-id="2"] .gachas-group'),
      ];
      const rightRailDrift = spreadDrift(rightRailEls);

      const tierTables = [...right.querySelectorAll('.tier-table')];
      let skillColDrift = 0;
      if (tierTables.length >= 2) {
        const refHeads = [...tierTables[0].querySelectorAll('thead th:not(.unit-head)')].map(th => {
          const r = th.getBoundingClientRect();
          return (r.left + r.right) / 2;
        });
        for (const tbl of tierTables.slice(1)) {
          const heads = [...tbl.querySelectorAll('thead th:not(.unit-head)')].map(th => {
            const r = th.getBoundingClientRect();
            return (r.left + r.right) / 2;
          });
          if (heads.length === refHeads.length) {
            for (let i = 0; i < heads.length; i++) {
              skillColDrift = Math.max(skillColDrift, Math.abs(heads[i] - refHeads[i]));
            }
          }
        }
      }
      skillColDrift = Number(skillColDrift.toFixed(1));

      let relTitleDrift = null;
      const evWithBanner = right.querySelector('.event-top[data-has-banner="true"] .event-info h3');
      const gcWithBanner = right.querySelector('.gacha-entry[data-has-banner="true"] .gacha-caption h3');
      if (evWithBanner && gcWithBanner) {
        relTitleDrift = Number(Math.abs(evWithBanner.getBoundingClientRect().left - gcWithBanner.getBoundingClientRect().left).toFixed(1));
      }

      return {
        stageCss: [Math.round(stageRect.width), Math.round(stageRect.height)],
        leftContentH,
        rightContentH,
        colHeightDiff: Math.abs(leftContentH - rightContentH),
        unusedLeft,
        unusedRight,
        alignment: {leftRailDrift, rightRailDrift, skillColDrift, relTitleDrift},
        domGachaCount: main.querySelectorAll('.gacha-entry').length,
        domEventCount: main.querySelectorAll('.event-entry').length,
        clipped,
        outside,
        fontMin,
      };
    }, targetSelector);

    if (metrics.clipped.length && !options.allowClip) {
      throw new Error(`Clipped elements: ${metrics.clipped.join(' | ')}`);
    }
    if (metrics.outside.length && !options.allowClip) {
      throw new Error(`Out-of-bounds elements: ${metrics.outside.join(' | ')}`);
    }

    fs.mkdirSync(path.dirname(path.resolve(outputPath)), {recursive: true});
    const png = await target.screenshot({animations: 'disabled'});
    fs.writeFileSync(outputPath, png);

    const scale360 = 360 / metrics.stageCss[0];
    const report = {
      cardId: card.id,
      bandId: card.bandId,
      bandName: card.band.name,
      title: card.title,
      output: path.resolve(outputPath),
      pixels3x: [png.readUInt32BE(16), png.readUInt32BE(20)],
      stageCss: metrics.stageCss,
      leftContentH: metrics.leftContentH,
      rightContentH: metrics.rightContentH,
      colHeightDiff: metrics.colHeightDiff,
      unusedLeft: metrics.unusedLeft,
      unusedRight: metrics.unusedRight,
      alignment: metrics.alignment,
      forbiddenAssetHits: forbiddenAssets.length,
      domEventCount: metrics.domEventCount,
      domGachaCount: metrics.domGachaCount,
      minFont: metrics.fontMin,
      minFontAt360: Number((metrics.fontMin.minPx * scale360).toFixed(2)),
      cdpFonts: fontCheck.allFonts,
      systemFonts: fontCheck.systemFonts,
      clipped: metrics.clipped,
      outside: metrics.outside,
    };

    if (options.reportPath) {
      fs.mkdirSync(path.dirname(path.resolve(options.reportPath)), {recursive: true});
      fs.writeFileSync(options.reportPath, JSON.stringify(report, null, 2));
    }
    return report;
  } finally {
    await browser.close();
  }
}

if (require.main === module) {
  const args = process.argv.slice(2);
  let reportPath = null;
  let mediaDir = null;
  let allowClip = false;
  let allowSystemFonts = false;
  const positional = [];
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--report') reportPath = args[++i];
    else if (args[i] === '--media-dir') mediaDir = args[++i];
    else if (args[i] === '--allow-clip') allowClip = true;
    else if (args[i] === '--allow-system-fonts') allowSystemFonts = true;
    else positional.push(args[i]);
  }
  const [input, output] = positional;
  if (!input || !output) {
    console.error('Usage: node render.cjs INPUT.json OUTPUT.png [--media-dir DIR] [--report FILE.json]');
    process.exit(1);
  }
  renderSupportCard(input, output, {reportPath, mediaDir, allowClip, allowSystemFonts})
    .then(rep => {
      console.log(`Card #${rep.cardId} (${rep.bandName}) -> ${rep.pixels3x[0]}x${rep.pixels3x[1]} (CSS ${rep.stageCss[0]}x${rep.stageCss[1]}) | L:${rep.leftContentH} R:${rep.rightContentH} diff:${rep.colHeightDiff} unused(L:${rep.unusedLeft},R:${rep.unusedRight}) | align(L:${rep.alignment.leftRailDrift},R:${rep.alignment.rightRailDrift},Sk:${rep.alignment.skillColDrift},Rel:${rep.alignment.relTitleDrift}) | minFont:${rep.minFont.minPx}px (${rep.minFontAt360}px@360 "${rep.minFont.sample}") | sysFonts:${rep.systemFonts.length}`);
    })
    .catch(err => {
      console.error(err);
      process.exitCode = 1;
    });
}

module.exports = {renderSupportCard};
