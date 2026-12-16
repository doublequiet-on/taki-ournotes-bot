'use strict';

function asset(name) {
  if (!/^[a-zA-Z0-9_-]+\.png$/.test(name)) throw new Error('Invalid card image name');
  return name.startsWith('live-') ? '/live/' + name : 'media/' + name;
}

function skillId(ident) {
  return Number.isInteger(ident) && ident > 0 ? `<span class="skill-id">ID ${ident}</span>` : '';
}

function localizeLabels(content, locale) {
  if (locale !== 'ja' && locale !== 'en') return;
  const labels = {
    '留影 Rank': ['ランク', 'Rank'], '留影卡 ID': ['スナップ ID', 'Snap ID'],
    '活动': ['イベント', 'Event'], '加成活动': ['ボーナスイベント', 'Bonus events'],
    '关联卡池': ['関連ガチャ', 'Featured banners'], '画面预览': ['プレビュー', 'Preview'],
    '实装时间': ['実装日', 'Released'], '等级基础值': ['基本パラメータ', 'Base stats'],
    '等级': ['レベル', 'Level'], '表演': ['パフォーマンス', 'Performance'],
    '技巧': ['テクニック', 'Technique'], '形象': ['ビジュアル', 'Visual'],
    '留影培养': ['スナップ育成', 'Snap training'], '支援技能': ['サポートスキル', 'Support skills'],
  };
  for (const el of content.querySelectorAll('h2, th, dt, dt span, .browser-tab, .ad-title, .address-card, .address-record, .preview-heading, .release-date, .playbill-masthead span, .rel-title, .rel-heading span')) {
    for (const node of el.childNodes) {
      if (node.nodeType !== Node.TEXT_NODE) continue;
      const text = node.textContent.trim();
      const key = Object.keys(labels).find(k => text === k || text.startsWith(k + ' '));
      if (key) node.textContent = node.textContent.replace(key, labels[key][locale === 'ja' ? 0 : 1]);
    }
  }
  const css = document.createElement('style');
  css.textContent = [
    'main :is(.game-copy,.skill-copy,.members-line,.names,h1,h3,.print-caption,.relation-caption,.tier-key){overflow-wrap:anywhere!important;white-space:normal!important}',
    'main :is(.names,.member-heading,.members-line){flex-wrap:wrap}',
    'main :is(.names span,.member-item){max-width:100%;white-space:normal!important}',
    'main .name,.names{font-size:17px!important}',
    'main :is(.base-block,.stats-table) th{white-space:normal!important;font-size:15px!important;overflow-wrap:anywhere}',
    'main :is(.growth,.growth-table,.levels,.bonus-table) :is(td,th):first-child{font-size:15px!important;white-space:normal!important;overflow-wrap:anywhere}',
    'main .role{font-size:15px!important;min-width:44px;writing-mode:horizontal-tb!important;white-space:nowrap!important}',
    'main :is(.game-copy,.skill-copy){line-break:auto;word-break:normal}',
    'main .skillhead h3,main .filter-body h3{font-size:19px!important}',
    'main .print-title h1, main .title-block h1 {font-size:30px!important;line-height:1.24!important}',
    'main :is(.release-date,.category,.category-badge,.card-id){font-size:16px!important}',
    'main .skill-range{font-size:15px!important}',
    'main .game-copy .clause{display:inline!important}',
  ].join('\n');
  if (locale === 'ja') {
    css.textContent += 'main .jp-title,main .print-title [lang="ja"]{display:none}';
  }
  document.head.append(css);
}

window.takiReady = (async function () {
  const model = window.__TAKI__;
  const {bandId} = model;
  const html = bandId === 1 || bandId === 0 ? notebook(model)
    : bandId === 3 ? desktop(model) : stage(model);
  const content = new DOMParser().parseFromString(html, 'text/html');
  const css = [...content.querySelectorAll('link[rel="stylesheet"]')].map(link => {
    const node = document.createElement('link');
    node.rel = 'stylesheet';
    node.href = link.getAttribute('href');
    if (new URL(node.href).origin !== location.origin) throw new Error('Invalid stylesheet');
    return new Promise((resolve,reject) => {
      node.onload = resolve;
      node.onerror = reject;
      document.head.append(node);
    });
  });
  for (const style of content.querySelectorAll('style')) document.head.append(style);
  localizeLabels(content,model.locale);
  document.body.replaceChildren(...content.body.children);
  const panel = document.querySelector('.ave-stage,.millsage-stage,.ikka-wall') || document.querySelector('main');
  panel.setAttribute('data-taki-root', '');
  document.documentElement.lang = model.locale === 'zh' ? 'zh-CN' : model.locale;
  await Promise.all(css);
  await Promise.all([...document.images].map(image => image.decode()));
  await document.fonts.ready;
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  if (bandId === 2) {
    const book = document.querySelector('.ave-book');
    const right = document.querySelector('main .leaf.right');
    const fold = document.querySelector('.ave-fold');
    fold.style.left = Math.round(right.getBoundingClientRect().left - book.getBoundingClientRect().left) + 'px';
  } else if (bandId === 5) {
    await drawCoverFloor(model.id, true, 'diagonal', false, false);
  }
})();
