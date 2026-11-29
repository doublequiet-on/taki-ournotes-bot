const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const render = require('./render.cjs');

const args = process.argv.slice(2);
const phone = args.includes('--phone');
const [outPath, mediaPath] = args.filter(arg => arg !== '--phone');
const output = path.resolve(outPath || path.join(__dirname, 'out', 'skill-checks'));
const media = path.resolve(mediaPath || path.join(__dirname, '.cache'));

async function checkCard(id, scenario, change, inspect) {
  const card = JSON.parse(fs.readFileSync(path.join(__dirname, 'examples', 'card-' + id + '.json'), 'utf8'));
  const skill = change(card);
  const input = path.join(output, scenario + '.json');
  fs.writeFileSync(input, JSON.stringify(card, null, 2));
  await render(input, path.join(output, scenario + '.png'), media, async page => {
    const article = page.locator('main article').filter({has: page.locator('h3', {hasText: skill.name})});
    assert.equal(await article.count(), 1);
    assert.equal(await article.locator('h3').textContent(), skill.name);
    await inspect(article, skill);
  }, {phone});
}

async function main() {
  fs.mkdirSync(output, {recursive: true});
  await checkCard(74, '74-extra-condition', card => {
    const skill = card.skills.find(s => s.annotation?.type === 'lifeScore');
    skill.clauses[1].condition = '编入同属性成员时，' + skill.clauses[1].condition;
    return skill;
  }, async (article, skill) => {
    if (phone) {
      const conditions = article.locator('.phone-effects > p');
      const tables = article.locator('.phone-levels');
      assert.equal(await conditions.count(), skill.clauses.length);
      for (const [i, clause] of skill.clauses.entries()) {
        assert.ok(await conditions.nth(i).isVisible());
        assert.equal(await conditions.nth(i).innerText(), clause.condition);
        assert.deepEqual(await tables.nth(i).locator('tbody td').allTextContents(), clause.values);
      }
      return;
    }
    const rows = article.locator('.effect');
    assert.equal(await rows.count(), skill.clauses.length);
    for (const [i, clause] of skill.clauses.entries()) {
      const condition = rows.nth(i).locator('.condition');
      assert.ok(await condition.isVisible());
      assert.equal(await condition.textContent(), clause.condition);
      assert.deepEqual(await rows.nth(i).locator('.level').allTextContents(), clause.values);
    }
  });
  await checkCard(80, '80-single-line', card => {
    const skill = card.skills[1];
    assert.ok(skill.sourceTexts.every(text => text.includes('\n')));
    skill.sourceTexts = skill.sourceTexts.map(text => text.replaceAll('\n', ' '));
    return skill;
  }, async (article, skill) => {
    const groups = article.locator(phone ? '.phone-verbatim' : '.source-group');
    assert.equal(await groups.count(), 5);
    for (const [i, text] of skill.sourceTexts.entries()) {
      const group = groups.nth(i);
      const condition = group.locator(phone ? 'p' : '.condition');
      assert.ok(await condition.isVisible());
      assert.equal(await group.locator(phone ? 'b' : '.source-level').innerText(), 'Lv.' + (i + 1) + (phone ? '' : ' 原文'));
      assert.equal(await condition.innerText(), text);
    }
  });
}

main().catch(error => { console.error(error); process.exitCode = 1; });
