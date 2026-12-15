'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {renderSupportCard} = require('./render.cjs');
const {normalizeCard, parseDescription, splitSkillName, highlightClause} = require('./schema.cjs');
const {renderDocument} = require('./layout.cjs');

const ROOT = __dirname;
const FROZEN = path.resolve(ROOT, 'examples');

function parseArgs(argv) {
  let outDir = path.resolve(ROOT, 'out/edge-checks');
  let scope = 'all';
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--out-dir') outDir = path.resolve(argv[++i]);
    else if (argv[i] === '--scope') scope = argv[++i];
    else throw new Error('Unknown argument: ' + argv[i]);
  }
  if (!['all', 'v3'].includes(scope)) throw new Error('Expected --scope all or v3');
  return {outDir, scope};
}

function loadFrozen(rel) {
  return JSON.parse(fs.readFileSync(path.join(FROZEN, rel), 'utf8'));
}

function runSchemaUnitAssertions() {
  // 1. splitSkillName edge cases
  assert.deepEqual(splitSkillName('（限定）得分UP'), {main: '（限定）得分UP', suffix: ''});
  assert.deepEqual(splitSkillName('COMBO辅助(Ave Mujica加成)'), {main: 'COMBO辅助', suffix: '(Ave Mujica加成)'});
  assert.deepEqual(splitSkillName('判定辅助（millsage加成）'), {main: '判定辅助', suffix: '（millsage加成）'});

  // 2. parseDescription inline parens, nested parens & trailing note reset
  const parenBlocks = parseDescription('得分提升20%（若为「Ave Mujica」成员则提升40%）');
  assert.equal(parenBlocks.length, 1);
  assert.equal(parenBlocks[0].cond, false);

  const nestedParen = parseDescription('基础效果（含（最多2次）若为「millsage」成员时除外）');
  assert.equal(nestedParen.length, 1, 'Nested parens must not falsely split inline condition');
  assert.equal(nestedParen[0].cond, false);

  const noteBlocks = parseDescription('基础效果\n若为「Ave Mujica」成员\n成员效果\n※全员共通：COMBO不断时额外+10%');
  assert.equal(noteBlocks.length, 3);
  assert.equal(noteBlocks[1].cond, true);
  assert.equal(noteBlocks[2].cond, false);

  // 3. highlightClause word boundaries, units, & keep-phrase wrapping
  const wb = highlightClause('GOODBYE BADGE DISMISS vs GOOD BAD MISS');
  assert.ok(wb.startsWith('GOODBYE BADGE DISMISS vs '), `Unexpected mid-word bold: ${wb}`);
  assert.ok(wb.includes('<b>GOOD</b> <b>BAD</b> <b>MISS</b>'));
  const kp = highlightClause('转化（最多10次）（最高240%）LIFE 15% LIFE回复50%（上限300）上限 10次');
  assert.ok(kp.includes('<span class="keep-phrase">（最多<b>10次</b>）</span>'));
  assert.ok(kp.includes('<span class="keep-phrase">（最高<b>240%</b>）</span>'));
  assert.ok(kp.includes('<span class="keep-phrase">LIFE <b>15%</b></span>'));
  assert.ok(kp.includes('<span class="keep-phrase">LIFE回复<b>50%</b></span>'));
  assert.ok(kp.includes('<span class="keep-phrase">（上限<b>300</b>）</span>'));
  assert.ok(kp.includes('<span class="keep-phrase">上限 <b>10次</b></span>'));

  // 4. Order-independent gacha dedupe + enrichment & empty event/rank handling
  const base = loadFrozen('card-66-millsage.json');
  const testCard = JSON.parse(JSON.stringify(base));
  testCard.ranks = ['', null];
  testCard.growth = [];
  testCard.events = [
    {},
    {id: 4, name: 'Valid', dates: '2026.10.18 15:00 – 2026.10.26 20:59', targets: [{label: 'Empty', icons: [{name: 'X', image: ''}]}]},
  ];
  testCard.gachas = [
    {id: 16, name: '卡池A'},
    {id: '16', name: '卡池A重复', banner: 'gacha-12.png', role: '精选'},
    {name: '卡池B'},
    {id: 17, name: ' 卡池B ', banner: 'gacha-14.png', role: '期间限定'},
    {id: 18, name: ''},
    {id: 18, name: '卡池C补名', banner: 'gacha-14.png'},
    {name: '无ID池'},
    {name: '无ID池', banner: 'gacha-12.png', role: '复刻'},
    {},
    {id: null, name: null},
  ];
  const norm = normalizeCard(testCard);
  assert.deepEqual(norm.ranks, ['1', '2', '3', '4', '5'], 'Blank ranks must fall back to 1..5');
  assert.equal(norm.events.length, 1);
  assert.equal(norm.events[0].targets.length, 0);
  assert.equal(norm.events[0].dateSpan.year, '2026 年', 'Timestamped date span must extract year');
  assert.equal(norm.events[0].dateSpan.range, '10.18 – 10.26');
  assert.equal(norm.gachas.length, 4, `Expected 4 deduped gachas, got ${JSON.stringify(norm.gachas)}`);
  assert.equal(norm.gachas[0].banner, 'gacha-12.png');
  assert.equal(norm.gachas[0].role, '精选');
  assert.equal(norm.gachas[1].id, '17');
  assert.equal(norm.gachas[1].banner, 'gacha-14.png');
  assert.equal(norm.gachas[2].name, '卡池C补名');
  assert.equal(norm.gachas[3].banner, 'gacha-12.png');
  assert.equal(norm.gachas[3].role, '复刻');

  // 5. Dynamic Lv.1 -> N range label & rowless skills in layout.cjs
  const sixLv = JSON.parse(JSON.stringify(base));
  sixLv.skills[0].rows[0].values = ['5次', '6次', '7次', '8次', '9次', '10次'];
  assert.ok(renderDocument(normalizeCard(sixLv)).includes('Lv.1 → 6'));

  const singleAndEmpty = JSON.parse(JSON.stringify(base));
  singleAndEmpty.skills[0].rows[0].values = ['5次'];
  singleAndEmpty.skills[1].rows = [];
  const singleHtml = renderDocument(normalizeCard(singleAndEmpty));
  assert.ok(singleHtml.includes('>Lv.1<'), '1-level + rowless skill must show Lv.1, not Lv.1 -> 5');
  assert.ok(!singleHtml.includes('Lv.1 → 5'));

  const allRowless = JSON.parse(JSON.stringify(base));
  allRowless.skills.forEach(s => { s.rows = []; });
  assert.ok(!renderDocument(normalizeCard(allRowless)).includes('range-tag'), 'All-rowless card must omit range-tag');

  // 6. Multi-event Ikka keeps EVERY event's own dates inline (never drops Event #2 or misattributes!)
  const ikkaBase = loadFrozen('card-72-ikka.json');
  const twoEv = JSON.parse(JSON.stringify(ikkaBase));
  twoEv.events = [
    {...ikkaBase.events[0], dates: ''},
    {...ikkaBase.events[0], id: 302, name: '第二期跨年活动', dates: '2026.12.28 – 2027.01.08'},
  ];
  const twoEvHtml = renderDocument(normalizeCard(twoEv));
  assert.ok(!twoEvHtml.includes('has-cal-strip'), 'Multi-event Ikka must not hoist event 2 date above event 1');
  assert.ok(twoEvHtml.includes('2026.12.28 – 2027.01.08'), 'Multi-event Ikka must preserve Event #2 dates');

  console.log('[UNIT] schema + layout unit assertions PASS');
}

function buildEdgeFixtures(scope) {
  const millsage = loadFrozen('card-66-millsage.json');
  const ikka = loadFrozen('card-72-ikka.json');

  // Edge 1: millsage 5 members + long skill copy + extra tier row + 2 gachas
  const edgeMillsageLong = JSON.parse(JSON.stringify(millsage));
  edgeMillsageLong.id = 911;
  edgeMillsageLong.members = ['琴平凪', '滨崎茉幌', '汐见萤', '和泉朋花', '伊泽枣'];
  edgeMillsageLong.title = '花窗映照的五重和声与静谧午后';
  edgeMillsageLong.skills[0].description =
    '装配此技能的成员发动演出技能期间，将GREAT转化为PERFECT（最多10次），且全队连击保持期间得分额外提升12%\n' +
    '若为「millsage」成员\n' +
    '对GOOD也生效，同时每次转化额外回复LIFE 30（上限300）';
  edgeMillsageLong.skills[0].rows.push({label: 'millsage成员上限', values: ['150', '180', '210', '240', '300']});
  edgeMillsageLong.gachas = [
    ...millsage.gachas,
    {id: 12, name: '重复ID应去重', banner: 'gacha-12.png'},
    {id: 19, name: '白百合回响特别纪念精选招募', banner: 'gacha-12.png', role: '纪念复刻'},
  ];

  // Edge 2: millsage 6-rank + long bonus label + 6-level skill + long tier label + bannerless + 2 events
  const edgeMillsageHard = JSON.parse(JSON.stringify(millsage));
  edgeMillsageHard.id = 912;
  edgeMillsageHard.ranks = ['1', '2', '3', '4', '5', '6'];
  edgeMillsageHard.growth = edgeMillsageHard.growth.map(r => [...r, r[r.length - 1]]);
  edgeMillsageHard.skills[0].rows = [
    {label: 'millsage成员额外回复上限', values: ['40.0%', '50.0%', '60.0%', '75.0%', '90.0%', '100.0%']},
  ];
  edgeMillsageHard.skills[1].rows = [
    {label: '最多', values: ['4次', '5次', '6次', '7次', '9次', '10次']},
  ];
  edgeMillsageHard.events = [
    {
      ...millsage.events[0],
      banner: '',
      bonuses: [
        ['活动综合力合计', '+60%', '+70%', '+80%', '+90%', '+100%', '+110%'],
        ['其中专属', '+30%', '+35%', '+40%', '+45%', '+50%', '+55%'],
      ],
    },
    {
      ...millsage.events[0],
      id: 22,
      name: '复刻白百合回响巡演',
      dates: '2026.12.01 – 12.09',
      banner: '',
      bonuses: [['合计', '+60%', '+70%', '+80%', '+90%', '+100%', '+110%']],
    },
  ];
  edgeMillsageHard.gachas = [{id: 21, name: '无横幅测试纪念卡池（6阶培养验证）', banner: '', role: '限定'}];

  // Edge 3: Ikka 5 members + long multi-clause skill (LIFE 15 + 最高240%) + event without dates + bannerless & 2 gachas
  const edgeIkkaLong = JSON.parse(JSON.stringify(ikka));
  edgeIkkaLong.id = 913;
  edgeIkkaLong.members = ['须贺蕾美', '高津阳香', '新妻怜衣', '宫永希', '千早爱音'];
  edgeIkkaLong.title = '排练室加演与五人合奏的通宵笔记';
  edgeIkkaLong.skills[0].description =
    '所设置成员的演出技能发动期间，额外使连击中断时自动保持连击（最多2次），并使全队PERFECT得分提升15%（最高240%）\n' +
    '若为「一家Dumb Rock!」成员\n' +
    '发动期间每次点击额外回复LIFE 15（上限225），且全员属性加成同步生效';
  delete edgeIkkaLong.events[0].dates;
  edgeIkkaLong.events[0].banner = '';
  edgeIkkaLong.gachas = [
    ...ikka.gachas,
    {id: 22, name: '周末排练室全员必得特别招募', banner: ''},
  ];

  // Edge 4: Ikka hard adversary repro — long tier label ("一家Dumb Rock!成员上限") + 6-level 100.0%..200.0% + 2 dated events
  const edgeIkkaHard = JSON.parse(JSON.stringify(ikka));
  edgeIkkaHard.id = 915;
  edgeIkkaHard.skills[0].rows = [
    {label: '通常', values: ['200', '250', '300', '350', '400', '450']},
    {label: '一家Dumb Rock!成员上限', values: ['400', '500', '600', '700', '800', '900']},
  ];
  edgeIkkaHard.skills[1].rows = [
    {label: '通常', values: ['100.0%', '120.0%', '140.0%', '160.0%', '180.0%', '200.0%']},
    {label: '一家Dumb Rock!成员', values: ['100.0%', '120.0%', '140.0%', '160.0%', '180.0%', '200.0%']},
  ];
  edgeIkkaHard.events = [
    ikka.events[0],
    {
      ...ikka.events[0],
      id: 302,
      name: '跨年排练室特别对演',
      dates: '2026.12.28 – 2027.01.08',
    },
  ];

  // Edge 5: Ikka sparse / missing optional fields + zero relations
  const edgeIkkaSparse = JSON.parse(JSON.stringify(ikka));
  edgeIkkaSparse.id = 914;
  delete edgeIkkaSparse.originalTitle;
  delete edgeIkkaSparse.category;
  delete edgeIkkaSparse.startDate;
  edgeIkkaSparse.events = [];
  edgeIkkaSparse.gachas = [];

  const fixtures = [
    {slug: 'edge-millsage-5m-long', data: edgeMillsageLong, expectGachas: 2, expectEvents: 1, checkRelAlign: true},
    {slug: 'edge-millsage-6rank-6lv-2ev', data: edgeMillsageHard, expectGachas: 1, expectEvents: 2, checkRelAlign: false},
    {slug: 'edge-ikka-5m-long-nodates', data: edgeIkkaLong, expectGachas: 2, expectEvents: 1, checkRelAlign: false},
    {slug: 'edge-ikka-longlabel-6lv-2ev', data: edgeIkkaHard, expectGachas: 1, expectEvents: 2, checkRelAlign: true},
    {slug: 'edge-ikka-sparse-norel', data: edgeIkkaSparse, expectGachas: 0, expectEvents: 0, checkRelAlign: false},
  ];

  if (scope === 'all') {
    const ave = loadFrozen('card-76-ave.json');
    fixtures.push({slug: 'edge-ave-baseline', data: ave, expectGachas: 2, expectEvents: 1, checkRelAlign: false});

    // Edge 6: Ave Mujica 5-member full stage-alias wrapping + long skill copy + 3 gacha tickets
    const edgeAveLong = JSON.parse(JSON.stringify(ave));
    edgeAveLong.id = 916;
    edgeAveLong.members = [
      'Doloris / 三角初华',
      'Mortis / 若叶睦',
      'Timoris / 八幡海铃',
      'Amoris / 祐天寺若麦',
      'Oblivionis / 丰川祥子',
    ];
    edgeAveLong.skills[0].description =
      '所设置成员的演出技能发动期间，每4次PERFECT得分提升20%（最高120%），并同步强化全体剧场共鸣\n' +
      '若为「Ave Mujica」成员\n' +
      '每2次PERFECT触发且上限提升至240%，连击不断期间额外回复LIFE 15（上限150）';
    edgeAveLong.gachas = [
      ...ave.gachas,
      {id: 18, name: '暗夜假面特别复刻必得招募', banner: 'gacha-17.png', role: '期间限定'},
    ];
    fixtures.push({slug: 'edge-ave-5m-long', data: edgeAveLong, expectGachas: 3, expectEvents: 1, checkRelAlign: false});
  }
  return fixtures;
}

async function main() {
  const {outDir, scope} = parseArgs(process.argv.slice(2));
  runSchemaUnitAssertions();
  fs.mkdirSync(outDir, {recursive: true});
  const fixtures = buildEdgeFixtures(scope);
  const summary = [];

  for (const fx of fixtures) {
    const inJson = path.join(outDir, `${fx.slug}.json`);
    const outPng = path.join(outDir, `${fx.slug}-3x.png`);
    const repJson = path.join(outDir, `${fx.slug}-report.json`);
    fs.writeFileSync(inJson, JSON.stringify(fx.data, null, 2), 'utf8');
    const rep = await renderSupportCard(inJson, outPng, {reportPath: repJson});
    assert.equal(rep.domGachaCount, fx.expectGachas, `${fx.slug}: gacha count mismatch`);
    assert.equal(rep.domEventCount, fx.expectEvents, `${fx.slug}: event count mismatch`);
    assert.equal(rep.systemFonts.length, 0, `${fx.slug}: unexpected system fonts ${rep.systemFonts}`);
    assert.equal(rep.clipped.length, 0, `${fx.slug}: clipped ${rep.clipped}`);
    assert.equal(rep.outside.length, 0, `${fx.slug}: outside ${rep.outside}`);
    assert.equal(rep.forbiddenAssetHits, 0, `${fx.slug}: forbidden instrument/old asset hit!`);
    assert.ok(rep.alignment.leftRailDrift <= 1.5, `${fx.slug}: leftRailDrift ${rep.alignment.leftRailDrift} > 1.5`);
    assert.ok(rep.alignment.rightRailDrift <= 1.5, `${fx.slug}: rightRailDrift ${rep.alignment.rightRailDrift} > 1.5`);
    assert.ok(rep.alignment.skillColDrift <= 1.5, `${fx.slug}: skillColDrift ${rep.alignment.skillColDrift} > 1.5`);
    if (fx.checkRelAlign) {
      assert.ok(
        rep.alignment.relTitleDrift !== null && rep.alignment.relTitleDrift <= 1.5,
        `${fx.slug}: relTitleDrift ${rep.alignment.relTitleDrift} > 1.5`
      );
    }
    summary.push(rep);
    console.log(
      `[EDGE PASS] ${fx.slug}: CSS ${rep.stageCss.join('x')} | L:${rep.leftContentH} R:${rep.rightContentH} diff:${rep.colHeightDiff} | align(L:${rep.alignment.leftRailDrift},R:${rep.alignment.rightRailDrift},Sk:${rep.alignment.skillColDrift},Rel:${rep.alignment.relTitleDrift}) | minFont:${rep.minFont.minPx}px (${rep.minFontAt360}px@360) | sysFonts:0`
    );
  }
  fs.writeFileSync(path.join(outDir, 'edge-summary.json'), JSON.stringify(summary, null, 2), 'utf8');
}

main().catch(err => {
  console.error(err);
  process.exitCode = 1;
});
