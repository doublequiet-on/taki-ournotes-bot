function related(rows=[]){
  const esc=value=>String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
  if(!rows.length)return ''
  const ordered=rows
  const historical=false
  function symbol(value,label,compact=false,showName=historical){
    if(!['number','string'].includes(typeof value))return ''
    const key=Number(value)
    if(![1,2,3,4,5,99].includes(key))return ''
    const name=key===99?'全属性':['','红','蓝','绿','黄','紫'][key]+(historical&&compact?'':'色')
    const alt=showName?'':label+name
    return `<span class="mark"><img src="assets/attr${key}.png" alt="${alt}">${showName?name:''}</span>`
  }
  function item(e){
    const title=e.title
    const different=Number(e.regular)!==Number(e.attr)
    const arrow='<svg width="34" height="22" aria-hidden="true" viewBox="0 0 34 22"><path d="M2 11H31M22 2L31 11L22 20" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/></svg>'
    const active=symbol(e.attr,'活动曲目属性',different)
    const regular=different&&active?symbol(e.regular,'常规属性',true):''
    const prior=!regular?'':historical?`<span>常规</span>${regular}<span aria-hidden="true">→</span>`:'<span class="track-title">本曲属性：</span>'+regular+arrow
    const attr=historical&&active?`<span class="song-condition"><span>${e.kind}曲</span>${active}</span>`:(regular?active:'')
    const track=attr?`<div class="relation-track">${prior}${attr}</div>`:''
    const early=e.early?'<b class="early-song">先行曲</b>':''
    const normal=e.early&&e.normalAt?`<div>常规开放<time>${esc(e.normalAt)}</time></div>`:''
    const groups=e.bands??(e.band?[{label:e.band,logo:e.logo}]:[])
    const logos=groups.filter(b=>b?.label).map(b=>b.logo?`<img class="band-mark" src="ratings/header/logo-${esc(b.logo)}.png" alt="${esc(b.label)}">`:`<b>${esc(b.label)}</b>`)
    const marks=(e.bonuses??[e.bonus]).map(v=>symbol(v,'加成属性',false,true)).filter(Boolean)
    const multi=logos.length>1||marks.length>1
    const group=items=>multi?`<div class="many">${items.join('')}</div>`:items.join('')
    const band=logos.length?`<div>加成乐队${group(logos)}</div>`:''
    const bonus=marks.length?`<div>加成属性${group(marks)}</div>`:''
    return `<div class="relation" data-event="${esc(e.id)}">
      <div class="relation-heading"><strong >${esc(title)}</strong><span>${early}${esc(e.mode)}<b>#${esc(e.id)}</b></span></div>
      <div class="relation-body">
        ${e.banner?`<img class="relation-banner" src="${esc(e.banner)}" alt="${esc(title)}">`:''}
        <div class="relation-data${normal?' has-normal':''}">
          <div>活动开始<time>${esc(e.start)}</time></div>
          <div>活动结束<time>${esc(e.end)}</time></div>
          ${normal}
          ${track}
        </div>
      </div>
      ${band||bonus?`<div class="relation-bonus${multi?' multi':''}">${band}${bonus}</div>`:''}
    </div>`
  }
  return `<section class="related"><h2>关联活动</h2>${ordered.map(item).join('')}</section>`
}
