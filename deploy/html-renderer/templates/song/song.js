const model = window.__TAKI__
const sheet=document.querySelector('#print')
const fmt=n=>n==null?"—":n.toLocaleString('en-US')
const escapeText=x=>String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const img=(name,alt,cls='')=>`<img class="${cls}" src="assets/${name}.png" alt="${escapeText(alt)}">`
const missingCover=model.locale==='ja'?'未取得':model.locale==='en'?'No cover':'曲封<br>未获取'
const cover=s=>!s.cover?`<span class="cover unavailable">${missingCover}</span>`:`<img class="cover" src="${s.cover}" alt="${escapeText(s.title)}">`
const badge=(a,c)=>a?img('attr'+a,c,'attr'):''
const mission=m=>img('gekisou-'+m.toLowerCase(),m,'mission')
const missionNo=i=>['第一段','第二段','第三段'][i]
const tone=i=>['ez','nm','hd','ex'][i]
const section=(name,qualifier='')=>`<h2>${name}${qualifier?`<span>${qualifier}</span>`:''}</h2>`
const reward=r=>`<div class="item">${r.image?`<img src="${r.image}" alt="${escapeText(r.label)}">`:escapeText(r.label)}<span>×${fmt(r.amount)}</span></div>`
const duration=ms=>ms==null?"—":`${Math.floor(ms/60000)}:${String(Math.floor(ms/1000)%60).padStart(2,'0')}.${String(ms%1000).padStart(3,'0')}`
const headerLogos=new Map([['MyGO!!!!!',1],['Ave Mujica',2],['夢限大みゅーたいぷ',3],['梦限大MewType',3],['millsage',4],['一家Dumb Rock!',5]])
const crychicMark=new URL('marks/crychic-source.png',document.currentScript.src).href
function songHeader(s){
  const logo=headerLogos.get(s.band)
  const latin=/^[A-Za-z]/.test(s.title)&&/[gjpqy]/.test(s.title)
  const title=escapeText(s.title).replace(/(\([^()]+\))$/, '<span class="subtitle">$1</span>')
  const band=s.band==='CRYCHIC'
    ? `<img class="band-logo crychic" src="${crychicMark}" alt="CRYCHIC">`
    : logo ? `<img class="band-logo" src="ratings/header/logo-${logo}.png" alt="${escapeText(s.band)}">`
    : `<span class="band" lang="ja">${escapeText(s.band)}</span>`
  return `<header>
    <div class="sleeve"><div class="disc"></div>${cover(s)}</div>
    <div class="identity">
      <div class="titleline${latin?' latin':''} ${Array.from(s.title).length>=7?'long':''}">${badge(s.attr,'常规'+s.color)}<h1 lang="ja">${title}</h1></div>
      <div class="attrline">${band}</div>
    </div>
    <span class="id">#${s.id}</span>
  </header>`
}
// The archived comparison page supplies its own original-size marks.
function difficulty(name){
  return `<img src="ratings/difficulty-${name.toLowerCase()}.png" alt="${name}">`
}
function intro(s){
  const names=['作词','作曲','编曲']
  return `${songHeader(s)}
  <div class="levels">${s.charts.map((c,i)=>`<div class="level ${tone(i)}"><strong>${difficulty(c.name)}</strong><b>${c.level??"—"}</b><span>${c.notes??"—"} <small>Note</small></span></div>`).join('')}</div>
  <div class="credits">${s.credits.map((v,i)=>`<div><span>${names[i]}</span><b lang="ja">${escapeText(v||'未获取')}</b></div>`).join('')}</div>
  <div class="stats"><div>曲长<b>${duration(s.duration)}</b></div><div>BPM<b>${s.bpm}</b></div><div>实装时间<b>${escapeText(s.published)}</b></div></div>`
}
function segments(s){
  const arrow='<svg aria-hidden="true" viewBox="0 0 36 22"><path d="M2 11H33M24 2L33 11L24 20" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/></svg>'
  return '<div class="missions flow">'+s.tasks.map((m,i)=>`<div><b>${i?arrow:''}${mission(m)}${m}</b><span>${(s.fever[i]||[]).map(t=>t.toFixed(3)).join('–')} 秒</span></div>`).join('')+'</div>'
}
function play(s){
  const total=Math.ceil(s.last/10)*10
  const x=t=>t*610/total
  const tall=Math.max(...s.density)
  const step=total>130?30:20
  const ticks=Array.from({length:Math.floor((total-15)/step)+1},(_,i)=>i*step).concat(total)
  const graph=`<svg class="timeline" viewBox="-25 0 660 166" role="img" aria-label="EXPERT 技能覆盖与谱面 Note 分布">
    <defs><linearGradient id="note-ink" gradientUnits="userSpaceOnUse" x1="0" x2="610">
      ${s.windows.map(w=>`<stop offset="${w.start/total}" stop-color="#657fc0"/><stop offset="${w.start/total}" stop-color="#b5f3ff"/>
        <stop offset="${(w.start+s.skillSeconds)/total}" stop-color="#b5f3ff"/><stop offset="${(w.start+s.skillSeconds)/total}" stop-color="#657fc0"/>`).join('')}
    </linearGradient>
    <linearGradient id="fade" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#172450" stop-opacity="0"/><stop offset="1" stop-color="#172450" stop-opacity=".42"/></linearGradient></defs>
    <rect width="610" y="43" height="77" fill="#111931"/>
    ${ticks.map(t=>`<path d="M${x(t)} 43V127" stroke="#778cc0" stroke-opacity=".55"/><text x="${x(t)}" y="154">${t}</text>`).join('')}
    ${s.windows.map(w=>`<rect x="${x(w.start)}" y="41" width="${x(s.skillSeconds)}" height="79" fill="#49a6b7" fill-opacity=".19"/>`).join('')}
    ${s.density.map((n,i)=>n?`<rect x="${x(i/2)}" y="${119-n*71/tall}" width="${Math.max(1,x(.5)-.72)}" height="${n*71/tall}" fill="url(#note-ink)"/>`:'').join('')}
    <rect x="0" y="43" width="610" height="76" fill="url(#fade)"/>
    ${s.windows.map((w,i)=>`<path stroke="#86d7e8" stroke-width="1.6" d="M${x(w.start)} 119V41h${x(s.skillSeconds)}v78" fill="none"/><text class="marker" x="${x(w.start+2.5)}" y="31">${i+1}</text>`).join('')}
    <path d="M0 120H610" stroke="#93a3ce" stroke-width="2"/></svg>`
  const heading='激奏段'
  return `<section>${section(heading,'EXPERT')}
    ${segments(s)}
    </section>
    <section>${section('技能时间轴','EXPERT　每次 '+s.skillSeconds+' 秒')}
    <div class="chart"><div class="axis ${s.windows.at(-1).start/total>.82?'left':''}">时间（秒）</div>${graph}</div>
    <div class="windows">${s.windows.map((w,i)=>`<div><strong>${i+1}</strong><span>${w.start.toFixed(3)} 秒</span><b>${w.count} <small>Note</small></b></div>`).join('')}</div>
    </section>`
}
function prizes(s){
  const thresholds=['25%','50%','75%','FC']
  return (s.score.length?`<section>${section('得分奖励')}
    <div class="scores">${s.score.map(z=>`<div><img class="score-emblem" src="ratings/score-${z.rank}.png" alt="${z.rank}"><span>${fmt(z.target)} <small>分</small></span>${reward(z)}</div>`).join('')}</div>
    </section>`:'')+(s.combo.length?`<section>${section('连击奖励')}
    <div class="combos">
      <div class="row"><span>${'连击数'}</span>${thresholds.map(label=>`<span>${label}</span>`).join('')}</div>
      ${s.combo.map((r,i)=>`<div class="row ${tone(i)}"><strong>${difficulty(s.charts[i].name)}</strong>${r.map(z=>!z?'<div>—</div>':`<div><b>${z.target??"—"}</b>${reward(z)}</div>`).join('')}</div>`).join('')}
    </div></section>`:'')
}
function songName(title){
  const name=escapeText(title)
  const suffix=name.match(/\s?(\([^()]+\))$/)
  if(suffix)return name.slice(0,suffix.index)+'<span class="edition">'+suffix[0]+'</span>'
  if(name==='これはぼくたちの生存のあらすじ')return '<span class="phrase">これはぼくたちの</span><wbr><span class="phrase">生存のあらすじ</span>'
  if(name.endsWith('ノイズ'))return name.slice(0,-3)+'<wbr>ノイズ'
  return name
}
function list(rows){
  const same=rows.length>0&&rows.every(row=>row.band===rows[0].band)
  const artist=same?rows[0].band:''
  const logo=headerLogos.get(artist)
  const solo=logo||artist==='CRYCHIC'
  const shared=!same&&rows.length>0&&rows.every(r=>r.attr===rows[0].attr)&&[1,2,3,4,5].includes(rows[0].attr)
  const common=shared?img('attr'+rows[0].attr,rows[0].color,'lead-attr'):''
  const mark=solo?`<img src="${logo?`ratings/header/logo-${logo}.png`:crychicMark}" class="lead-band" alt="${escapeText(artist)}">`:common
  sheet.classList.toggle('solo',!!solo)
  const [heading,unit]=model.locale==='ja'?['楽曲','曲']:model.locale==='en'?['Songs',rows.length===1?'song':'songs']:['歌曲','首']
  sheet.style.setProperty('--index-width', (18+17*String(rows.length).length)+'px')
  return `<div class="listhead">${mark}<h1>${heading}</h1>${model.dateLabel?'<small>'+escapeText(model.dateLabel)+'</small>':''}<span>${rows.length} ${unit}</span></div>`+
    rows.map(s=>`<article>
    <span class="position">${s.number}</span>
    <div class="jacket">${cover(s)}${badge(s.attr,s.color)}</div>
    <div class="songname" lang="ja">
      <b class="songtitle${Array.from(s.title).length>11?' wide':''}">${songName(s.title)}</b>
      <span class="byline">${solo?'':`<span class="group">${escapeText(s.band)}</span>`}<span class="songid">#${s.id}</span></span>
    </div>
    <div class="order">${s.tasks.map(m=>`<span class="${m.toLowerCase()}">${mission(m)}</span>`).join('')}</div>
    <div class="grades">${s.charts.map((c,i)=>`<div class="${tone(i)}" aria-label="${c.name} ${c.level??"—"}"><b>${c.level??"—"}</b></div>`).join('')}</div>
    </article>`).join('')
}
// Text replies bypass artwork generation. A missing jacket may surface only on image load.

const detail = model.detail
sheet.dataset.output='image'
if(detail)sheet.dataset.scene=detail.id
sheet.className=detail?'detail':'list'
sheet.innerHTML=detail
  ? intro(detail)+play(detail)+prizes(detail)+related(detail.events,model.attributes)
  : list(model.rows)
if (model.notice) {
  const caption=document.createElement('div')
  caption.className='source-notice'
  caption.textContent=model.notice
  sheet.append(caption)
}
window.takiReady = Promise.all([...document.images].map(image=>image.decode()))
