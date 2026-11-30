const fs = require('node:fs/promises');
const path = require('node:path');
const {createRequire} = require('node:module');
const ref = __dirname;
const {build} = require('esbuild');
const {chromium} = require('playwright-core');
const read = p => fs.readFile(p,'utf8');
const example = async name => JSON.parse(await read(path.join(ref,'examples',name+'.json')));
// Capture one viewport at a time. An oversized Chromium capture can wrap
// its raster surface at device row 16384 even when the PNG header is correct.
async function captureTallSheet(page, sheet, output) {
  const {PNG} = require('pngjs');
  const {width,height,scale} = await sheet.evaluate(el=>({
    width:el.offsetWidth, height:el.offsetHeight, scale:devicePixelRatio,
  }));
  const image = new PNG({width:width*scale,height:height*scale});
  const viewportHeight = page.viewportSize().height;
  try {
    for (let y=0;y<height;y+=viewportHeight) {
      const top = await page.evaluate(async requested=>{
        window.scrollTo(0,requested);
        await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
        return window.scrollY;
      },y);
      const tile = PNG.sync.read(await page.screenshot({animations:'disabled',scale:'device'}));
      const sourceY = (y-top)*scale;
      const rows = Math.min(viewportHeight,height-y)*scale;
      if (tile.width!==image.width || sourceY<0 || sourceY+rows>tile.height)
        throw new Error('Viewport does not cover the requested sheet rows at '+y);
      PNG.bitblt(tile,image,0,sourceY,tile.width,rows,0,y*scale);
    }
    await fs.writeFile(output,PNG.sync.write(image));
  } finally {
    await page.evaluate(()=>window.scrollTo(0,0));
  }
}

async function main() {
  const input = path.join(ref,'examples/cards.json');
  const {execFileSync} = require('node:child_process');
  let cards = JSON.parse(execFileSync(process.env.PYTHON || 'python',[path.join(ref,'readings.py'),input],{maxBuffer:8*1024*1024}));
  if (process.argv.includes('--mewtype')) cards = cards.filter(c=>c.display.people.some(p=>p.band===3));
  const byPeople = new Map();
  for (const card of cards) {
    const key = card.display.people.map(p=>p.id).sort((a,b)=>a-b).join(',');
    if (!byPeople.has(key)) byPeople.set(key,[]);
    byPeople.get(key).push(card);
  }
  const groups = [...byPeople.values()];
  {
    const rank = new Map((await example('member-order')).map((face,i)=>[face,i]));
    function groupOrder(group) {
      const people = group[0].display.people;
      const band = people[0].band;
      const crossesBands = people.some(person => person.band !== band);
      const members = people.map(person => rank.get('face-'+person.id+'.png')).sort((a,b)=>a-b);
      // Cross-band rows lead the sheet. Each band then leads with its group rows.
      return [crossesBands ? -1 : band, people.length === 1 ? 1 : 0, ...members];
    }
    groups.sort((a,b)=>{
      const left = groupOrder(a), right = groupOrder(b);
      for (let i=0;i<Math.min(left.length,right.length);i++) {
        if (left[i] !== right[i]) return left[i]-right[i];
      }
      return left.length-right.length;
    });
    const rarity = ['SSR','EX','SR','R'];
    for (const group of groups) group.sort((a,b)=>rarity.indexOf(a.display.rarity)-rarity.indexOf(b.display.rarity)
      || a.record.card_type-b.record.card_type || a.record.id-b.record.id);
  }
  const width = 178 + 216*Math.max(...groups.map(g=>g.length));
  const assets = new Map(Object.entries((await example('media')).images).map(([name,spec])=>[spec.url,path.join(ref,'.cache/media',name)]));
  const themes = await example('themes');
  const source = path.join(ref,'.cache/haneoka');
  const bundle = await build({entryPoints:[path.join(__dirname,'sheet.js')],bundle:true,write:false,
    format:'iife',outdir:__dirname,nodePaths:[path.join(ref,'node_modules')],target:'chrome130',
    alias:{pinned:path.join(source,'src/lit'),'@haneoka/i18n':path.join(source,'packages/i18n/src/index.ts')},
    define:{'import.meta.env.SSR':'false'}});
  const css = [bundle.outputFiles.find(f=>f.path.endsWith('.css'))?.text || '',
    await read(path.join(ref,'list.css')),await read(path.join(__dirname,'sheet.css'))].join('\n');
  const html = `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><link rel="icon" href="data:,">
    <link rel="stylesheet" href="/fonts/roboto/wght.css"><link rel="stylesheet" href="/fonts/noto-sans-sc/wght.css">
    <style>${css}</style><body class="sample-120"></body></html>`;
  const browser = await chromium.launch({executablePath:process.env.BROWSER_PATH});
  try {
    const page = await browser.newPage({viewport:{width,height:900},deviceScaleFactor:3,locale:'zh-CN'});
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    await page.route('**/*',async route => {
      const url = new URL(route.request().url());
      const p = url.pathname;
      if (url.href === 'http://preview.invalid/') return route.fulfill({contentType:'text/html',body:html});
      let file = assets.get(url.href);
      if (url.origin === 'http://preview.invalid') {
        if (p.startsWith('/fonts/')) file = path.join(ref,'node_modules/@fontsource-variable',p.slice(7));
        if (p.startsWith('/media/')) file = path.join(ref,'.cache',p);
        if (p.startsWith('/frames/')) file = path.join(ref,'.cache/media','frame-'+path.basename(p));
        if (p === '/icons.svg') file = path.join(source,'public/icons.svg');
      }
      if (!file) {errors.push(url.href);return route.abort();}
      await route.fulfill({path:file});
    });
    await page.addInitScript(data=>Object.assign(window,data),{cards,groups,themes});
    await page.goto('http://preview.invalid/');
    await page.addScriptTag({content:bundle.outputFiles.find(f=>f.path.endsWith('.js')).text});
    await page.evaluate(async () => {
      const frames = [...new Set(window.cards.map(c=>c.display.rarity))].map(r=>{const i=new Image();i.src='/frames/'+r+'.png';return i;});
      await Promise.all([...document.images,...frames].map(i=>i.decode()));
      await document.fonts.ready;
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    });
    const checks = await page.evaluate(() => {
      const rows = [...document.querySelectorAll('article[data-id]')];
      const all = [...document.querySelectorAll('#sheet *')];
      return {cards:rows.map(r=>({id:+r.dataset.id,accent:getComputedStyle(r).getPropertyValue('--accent').trim(),names:[...r.closest('section').querySelectorAll('.names b')].map(b=>b.textContent),
          skills:[...r.closest('section').querySelectorAll('.effect')].map(e=>e.innerText),stats:[...r.querySelectorAll('.skill b')].map(b=>b.textContent)})),
        minFont:Math.min(...all.filter(e=>[...e.childNodes].some(n=>n.nodeType===3 && n.textContent.trim())).map(e=>parseFloat(getComputedStyle(e).fontSize))),
        overflow:all.filter(e=>e.getBoundingClientRect().width && (e.getBoundingClientRect().right>innerWidth+.5 || e.getBoundingClientRect().left<-.5)).map(e=>e.className),
        rightEdges:[...document.querySelectorAll('.reading b')].map(b=>b.getBoundingClientRect().right)};
    });
    const assert = require('node:assert/strict');
    assert.deepEqual(checks.cards.map(c=>c.id),groups.flat().map(c=>c.record.id));
    for (const [i,c] of checks.cards.entries()) {
      const d = groups.flat()[i].display;
      assert.deepEqual(c.names,[...d.people].sort((a,b)=>a.band-b.band||a.id-b.id).map(p=>p.name.zh));
      assert.deepEqual(c.stats.map(value=>value.replace(/\u200a/g,'')),d.skills.map(s=>s.reading));
      assert.equal(c.skills.length,0);
    }
    assert.equal(await page.locator('section .party').count(),groups.length);
    assert.equal(new Set(checks.cards.map(c=>c.id)).size,cards.length);
    assert.equal(checks.minFont,16);
    assert.deepEqual(checks.overflow,[]);
    assert.equal(new Set(checks.rightEdges).size,0);
    assert.deepEqual(errors,[]);
    {
      const aligned = await page.locator('.tile-column').evaluateAll(rows=>rows.every(row=>
        [...row.children].every((card,i)=>card.offsetTop===row.firstElementChild.offsetTop &&
          (!i || card.offsetLeft>row.children[i-1].offsetLeft))));
      assert.ok(aligned);
      const positions=await page.locator('.identity').evaluateAll(rows=>rows.map(row=>{
        const cardX=row.querySelector('.art').getBoundingClientRect().left;
        return [cardX-row.getBoundingClientRect().left,cardX];
      }));
      assert.ok(positions.every(([column,x])=>column===150 && x===positions[0][1]));
    }
    await fs.mkdir(path.join(ref,'out'),{recursive:true});
    const name = process.argv.includes('--mewtype') ? 'out/mewtype' : 'out/all';
    const sheet = page.locator('#sheet');
    const output = path.join(__dirname,name+'.png');
    if (await sheet.evaluate(el=>el.offsetHeight*devicePixelRatio>=16384))
      await captureTallSheet(page,sheet,output);
    else
      await sheet.screenshot({path:output});
    await page.locator('#sheet').screenshot({path:path.join(__dirname,name+'-preview.png'),scale:'css'});
    console.log(output, cards.length, 'cards in', groups.length, 'groups');
  } finally {await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
