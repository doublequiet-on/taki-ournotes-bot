function node(tag, cls, text) {
  const element = document.createElement(tag);
  if (cls) element.className = cls;
  if (text) element.textContent = text;
  return element;
}

function reading(value) {
  const element = node('div', 'max-value');
  const parts = value.match(/^([^\d+]*)(\+?\d+(?:\.\d+)?)(.*)$/);
  if (parts) {
    element.append(node('i', '', parts[1]), node('strong', '', parts[2]), node('i', '', parts[3]));
  } else {
    element.textContent = value;
  }
  return element;
}

function entry(row) {
  const line = node('div', 'skill-entry ' + row.change);
  const stamp = node('div', 'stamp');
  if (row.icon) {
    const img = node('img');
    img.src = row.icon;
    stamp.append(img);
  }
  stamp.append(reading(row.value));

  const heading = node('header');
  const name = node('b');
  const suffix = row.name.match(/（.*）$/);
  if (suffix) {
    name.append(row.name.slice(0, suffix.index), node('em', '', suffix[0]));
  } else {
    name.textContent = row.name;
  }
  const ids = node('div', 'id-list');
  for (const id of row.ids) ids.append(node('span', '', id));
  heading.append(name, ids);

  const description = node('div', 'description');
  const parts = row.description.split(/(\+?\d+(?:\.\d+)?(?:秒|%|次)?)/g);
  parts.forEach((part, i) => description.append(i % 2 ? node('strong', '', part) : part));
  line.append(stamp, heading, description);
  return line;
}

function column(group, missions) {
  const el = node('div', 'skill-column');
  el.style.setProperty('--accent', group.color);
  if (group.mission) {
    const heading = node('h3');
    const art = missions[group.mission];
    if (art) {
      const glyph = node('i');
      glyph.style.setProperty('--glyph', 'url(' + art + ')');
      heading.append(glyph);
    }
    heading.append(group.mission);
    el.append(heading);
  }
  const rows = node('div', 'entries');
  rows.append(...group.rows.map(entry));
  el.append(rows);
  return el;
}

export async function render(sheet, data) {
  sheet.id = 'skill-index';
  sheet.setAttribute('aria-label', data.title);
  const title = node('h1', '', data.title);
  title.append(node('small', '', data.level));
  sheet.append(title);
  for (const section of data.sections) {
    const heading = node('h2');
    heading.append(node('span', '', section.title));
    const grid = node('div', 'skill-columns');
    grid.dataset.kind = section.kind;
    grid.append(...section.columns.map(group => column(group, data.missions)));
    sheet.append(heading, grid);
  }
  if (data.notice) sheet.append(node('p', '', data.notice));

  await Promise.all(Array.from(document.images, img => img.decode()));
  await document.fonts.ready;
  for (const el of sheet.querySelectorAll('.max-value')) {
    const width = el.parentElement.clientWidth - 4;
    if (el.offsetWidth > width) el.style.transform = 'scaleX(' + width / el.offsetWidth + ')';
  }
}
