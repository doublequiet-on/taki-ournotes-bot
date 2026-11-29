// Reuse the finished band's artwork, then measure the phone composition at its final type size.
module.exports = async function arrangePhone({card, receipt}) {
  const old = document.querySelector('main');
  const find = selector => old.querySelector(selector);
  const make = (tag, cls, text) => {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    if (text != null) item.textContent = text;
    return item;
  };
  function table(headings, rows) {
    const t = make('table', 'phone-data');
    const head = t.createTHead().insertRow();
    for (const label of headings) head.append(make('th', '', label));
    const body = t.createTBody();
    for (const values of rows) {
      const row = body.insertRow();
      for (const value of values) row.insertCell().textContent = value;
    }
    return t;
  }
  const number = value => value.toLocaleString('en-US');
  const growth = card.cultivation;
  const main = make('main', 'phone-card');
  main.dataset.theme = String(card.bandId);
  main.style.setProperty('--frame',old.style.getPropertyValue('--frame'));
  const hero = make('header', 'phone-hero');
  const identity = make('div','phone-identity');
  const title = make('h1');
  title.innerHTML = receipt.title;
  identity.append(make('p','phone-band',card.band));
  identity.append(make('strong','phone-member',card.character), title);
  if (card.jpTitle !== card.title) identity.append(make('p','phone-jp',card.jpTitle));
  identity.append(make('p','phone-meta',`ID ${card.id} · ${card.category}`));
  if (card.jpDebutDate) identity.append(make('p','phone-debut','实装 '+card.jpDebutDate.replaceAll('-','.')));
  hero.append(find('.portrait-frame'), identity);
  const lineup = find('.ave-member-instruments,.band-shelf,.ensemble,.ikka-lineup');
  if (lineup) {
    if (card.bandId === 2) lineup.querySelectorAll('text').forEach(mark=>mark.remove());
    hero.append(lineup);
  }
  else if (card.bandId === 1) hero.style.setProperty('--ensemble',old.style.getPropertyValue('--corner-art'));
  main.append(hero);

  const stats = make('section','phone-stats');
  const max = card.maxLevel;
  const totals = make('div','phone-totals');
  for (const [label, amount] of [[`Lv.${max} 基础综合力`,card.stats.reduce((n,s)=>n+s.max,0)], ['满培养综合力',growth.total]]) {
    const reading = make('p');
    reading.append(make('span','',label), make('strong','',number(amount)));
    totals.append(reading);
  }
  stats.append(totals);
  if (card.bandId === 4) {
    const flower = find('.lily-readings .flower-art');
    if (flower) totals.append(flower);
  }
  const stages = [[`Lv.1`,card.stats.map(s=>s.initial)]];
  if (card.bandId === 3) {
    // The printed fader labels already identify the actual intermediate levels on this card.
    for (const mark of find('.fader-bank .strip').querySelectorAll('.read-mid-low .rl,.read-mid-high .rl')) {
      const lvl = Number(mark.textContent.trim().replace('Lv.',''));
      stages.push([`Lv.${lvl}`,growth.stats.map(s=>card.levelCurve[s.key][lvl-1])]);
    }
    stages.sort((a,b)=>Number(a[0].slice(3))-Number(b[0].slice(3)));
    const faders = find('.fader-bank').cloneNode(true);
    faders.querySelectorAll('text,.readout,.hit-area').forEach(node=>node.remove());
    const strips = [...faders.querySelectorAll('.strip')];
    strips.forEach((strip,i)=>{
      const y = Number(strip.querySelector('.level-fill').getAttribute('y1'));
      strip.setAttribute('transform',`translate(0 ${11+i*15-y})`);
    });
    faders.setAttribute('viewBox','0 0 242 50');
    faders.setAttribute('class','phone-faders');
    faders.setAttribute('aria-hidden','true');
    stats.append(faders);
  }
  stages.push([`Lv.${max} 基础`,card.stats.map(s=>s.max)]);
  if (growth.stats) stages.push(['满培养',growth.stats.map(s=>s.full)]);
  stats.append(table(['阶段',...card.stats.map(s=>s.label)],stages.map(([level,values])=>[level,...values.map(number)])));
  stats.append(make('p','phone-initial','Lv.1 综合力  '+number(card.stats.reduce((n,s)=>n+s.initial,0))));
  const breakdown = find('.bonus-breakdown');
  if (breakdown) stats.append(breakdown);
  else stats.append(make('p','phone-gains',`特训 ${growth.trainingStage-1} 次 +${number(growth.trainingBonus)}　觉醒 ${growth.awakeningStage-1} 次 +${number(growth.awakeningBonus)}`));
  main.append(stats);

  const body = make('div','phone-body');
  const skills = make('section','phone-skills');
  for (const [i,s] of card.skills.entries()) {
    const article = make('article','phone-skill');
    const heading = make('header');
    const icon = make('img');
    icon.src = '/media/'+encodeURIComponent(s.icon);
    const name = make('h3');
    name.innerHTML = receipt.skills[i].name;
    heading.append(icon,make('span','phone-role',s.role),name);
    article.dataset.skillRole = s.role;
    const effects = make('div','phone-effects');
    effects.innerHTML = receipt.skills[i].effects;
    article.append(heading,effects);
    skills.append(article);
  }
  body.append(skills);
  const links = make('section','phone-links');
  if (receipt.relations) {
    const entries = make('dl');
    entries.innerHTML = receipt.relations;
    for (const group of entries.children) {
      const pools = group.classList.contains('gachas');
      const label = group.querySelector('.stub-title') || group.querySelector('dt');
      links.append(make('h2','',label.textContent.trim()));
      for (const dd of group.querySelectorAll('dd')) {
        const record = make('article',pools ? 'phone-ticket' : 'phone-event');
        const caption = make('header');
        const serial = dd.querySelector('.relation-id') || group.querySelector('dt .relation-id');
        caption.append(make('span','',serial.textContent.trim()),make('h3','',dd.querySelector('.relation-name').textContent));
        record.append(dd.querySelector('.relation-banner'),caption);
        for (const note of dd.querySelectorAll('.event-role,.event-targets')) {
          // The pool serial printed on the old note now has its own place in the ticket.
          note.querySelector('.relation-id')?.remove();
          record.append(note);
        }
        const bonus = dd.querySelector('.bonus-table');
        if (bonus) {
          const rows=[...bonus.tBodies[0].rows];
          record.append(make('p','phone-scope',bonus.caption.textContent));
          record.append(table(['觉醒次数',...rows.map(r=>r.cells[0].textContent)],
            [...bonus.tHead.rows[0].cells].slice(1).map((rank,i)=>[rank.textContent,...rows.map(r=>r.cells[i+1].textContent)])));
        }
        links.append(record);
      }
    }
    if (card.bandId === 5 && card.relations.events.length) {
      for (const calendar of old.querySelectorAll('.calendar-head')) links.prepend(calendar.cloneNode(true));
    }
    body.append(links);
  }
  main.append(body);

  const scene = make('footer','phone-scene');
  scene.setAttribute('aria-hidden','true');
  const art = {2:'.ave-puppet-scene > svg',3:'.snack-corner img,.animal-orbit,.window-maru'};
  if (art[card.bandId]) scene.append(...old.querySelectorAll(art[card.bandId]));
  if (card.bandId === 2) {
    const cabinet = scene.querySelector('svg');
    // On the narrow page the five original puppet cases share a single stage row.
    const cases = [...cabinet.querySelectorAll(':scope > g[transform]')];
    for (const node of [...cabinet.children]) {
      if (node.tagName !== 'defs' && !cases.includes(node)) node.remove();
    }
    cabinet.querySelectorAll('text').forEach(mark=>mark.remove());
    cases.forEach((room, i) => room.setAttribute('transform',`translate(${i * 176 + 2} 3)`));
    cabinet.setAttribute('viewBox',`0 0 ${cases.length * 176} 155`);
  }
  if (card.bandId === 5) {
    const floor = document.querySelector('.live-wall canvas[data-material="painted-floor"]');
    if (floor) scene.append(floor);
  }
  main.append(scene);
  document.body.replaceChildren(main);
  await Promise.all([...main.querySelectorAll('img')].map(img=>img.decode()));
  await document.fonts.ready;

  function fitBanners() {
    for (const event of links.querySelectorAll('.phone-event')) {
      event.dataset.banner='inline';
      const heading = event.querySelector('header');
      const illustration = event.querySelector('img');
      if (heading.offsetHeight > illustration.offsetHeight + 12 || heading.scrollWidth > heading.clientWidth + 1) {
        event.dataset.banner='wide';
      }
    }
  }
  // A side insert must fit at the same type size and earn its space against normal flow.
  if (links.parentNode) {
    main.dataset.layout='stack';
    fitBanners();
    const stacked = body.getBoundingClientRect().height;
    main.dataset.layout='spread';
    fitBanners();
    const columns=[skills,links];
    const heights=columns.map(el=>el.getBoundingClientRect().height);
    const fits=columns.every(el=>[el,...el.querySelectorAll('table,th,td,p,h3')].every(n=>n.scrollWidth<=n.clientWidth+1));
    const gap=Math.abs(heights[0]-heights[1]);
    if (!fits || gap>Math.min(...heights)*0.28 || Math.max(...heights)>=stacked) {
      main.dataset.layout='stack';
      fitBanners();
    }
  } else main.dataset.layout='compact';
  // Base ornament depth on the measured end of the facts, not on the height of a stretched fold.
  const occupied = (links.lastElementChild || skills.lastElementChild).getBoundingClientRect().height;
  scene.style.height=Math.round(Math.min(94,Math.max(52,occupied*.32)))+'px';
};
