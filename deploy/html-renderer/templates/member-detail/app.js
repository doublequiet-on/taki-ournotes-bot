function fitLeaderHeading() {
  const head = document.querySelector('.skills article[data-skill-role="队长"] .skillhead');
  const title = head?.querySelector('h3');
  const role = head?.querySelector('.kind');
  if (!title) return;
  const size = parseFloat(getComputedStyle(title).fontSize);
  const original = title.style.fontSize;
  const text = document.createRange();
  text.selectNodeContents(title);
  const fits = () => {
    const rects = Array.from(text.getClientRects()).filter(rect => rect.width > 0);
    const line = role?.getBoundingClientRect() ?? rects[0];
    const right = title.parentElement.getBoundingClientRect().right;
    return line && rects.every(rect => rect.top < line.bottom && rect.bottom > line.top &&
      rect.right <= right + 0.5);
  };
  if (fits()) return;
  for (let next = size - 0.25; next >= Math.max(14, size * 0.82); next -= 0.25) {
    title.style.fontSize = next + 'px';
    if (fits()) return;
  }
  title.style.fontSize = original;
}

// Reveal the continuous leadwork in the gutters after the final column widths are set.
function shadeMillsageGlass() {
  const glass = document.querySelector('.window-glass');
  const bounds = glass.getBoundingClientRect();
  const layers = ['linear-gradient(#0004, #0004)'];
  for (const row of glass.querySelectorAll('.sequence')) {
    const cells = Array.from(row.children, cell => cell.getBoundingClientRect());
    for (let i = 1; i < cells.length; i++) {
      const x = (cells[i - 1].right + cells[i].left) / 2 - bounds.left;
      const y = (cells[i].top + cells[i].bottom) / 2 - bounds.top;
      layers.push(`radial-gradient(ellipse 18px 21px at ${x}px ${y}px, black 30%, transparent)`);
    }
  }
  glass.style.setProperty('--lead-mask', layers.join(', '));
}

// All card text in markup has already been escaped by member_html.sheet.
window.takiReady = (async () => {
  const {card, markup, articles, styles, notice, language} = window.__TAKI__;
  document.documentElement.lang = language;
  const {loadStyle, loadScript, artwork} = await import('./resources.js');
  await Promise.all(styles.map(loadStyle));
  document.body.innerHTML = markup;
  if (card.bandId === 4) {
    const lily = await artwork('./millsage/lily-specimen.svg');
    document.querySelector('[data-specimen]').outerHTML = lily.replaceAll('href="lily-field.svg#', 'href="./millsage/lily-field.svg#');
  }
  await loadScript(card.bandId === 3 ? './mewtype/fit-folds.js' : './base/fit-folds.js');
  await window.foldReady;
  let root = document.querySelector('main');
  if (card.bandId === 2) {
    const {default: arrange} = await import('./ave/theme.js');
    root = await arrange({characterId: card.characterId, growth: card.cultivation,
      articles, labels: card.stats.map(s => s.label), debut: card.jpDebutDate});
  } else if (card.bandId === 5) {
    root = await (await import('./ikka/wall.js')).default(card);
  } else if (card.bandId === 3) {
    root = await (await import('./mewtype/theme.js')).default(card);
  }
  await Promise.all([...document.images].map(image => image.decode()));
  await document.fonts.ready;
  fitLeaderHeading();
  if (card.bandId === 4) shadeMillsageGlass();
  if (notice) {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = 'display:inline-block;width:max-content;background:white';
    root.before(wrapper);
    wrapper.append(root);
    const caption = document.createElement('div');
    caption.textContent = notice;
    caption.style.cssText = 'white-space:pre-wrap;padding:8px 12px;font:16px sans-serif;color:#263751';
    wrapper.append(caption);
    root = wrapper;
  }
  root.setAttribute('data-taki-root','');
})();
