const view=readSheet()
const sheet=document.querySelector('#sheet')
const img=(src,cls='')=>src?`<img src="${src}" class="${cls}" alt="">`:'<span class="unknown">暂无图像</span>'
const kinds={MemberCard:'成员卡',SupportCard:'留影卡'}
const cycle=d=>({2:'每日',3:'每周',4:'每月'}[d]||'')
const cap=(r,many=false)=>r.limit?cycle(r.reset)+(many?'各 ':'')+r.limit+' 次':'不限'
function ticketTitle(g){
 const pieces=g.title.split(' SP贴纸交换所招募券专用 ')
 if(pieces.length!==2)return catalogueName(g)
 return '<span>'+pieces[0]+'</span> <span>'+pieces[1].replace('SSR','SSR ')+'</span>'
}
function frequency(d){
 const period=cycle(d.resetType)
 const amount=d.drawCount===1?'<b>'+d.limitCount+'</b> 抽':d.limitCount+' 次，每次 '+d.drawCount+' 抽'
 return '<span class="access-count">'+period+' '+amount+'</span>'
}
function recruitHeader(g){
 const compact=g.ticket.deals?.length||g.ticket.sale
 const tag=g.limited?'<span class="gh-limit">限定</span>':''
 const state=g.state&&g.state!=='时间未确认'?'<span class="gh-status'+(g.state==='开放中'?' now-open':'')+'">'+g.state+'</span>':''
 const meta='<div class="gh-meta"><b>#'+g.id+'</b><span>'+g.type+'</span>'+tag+'<span class="gh-zone">'+view.server+(g.start||g.end?' '+view.zone:'')+'</span>'+state+'</div>'
 const title='<h1>'+(compact?ticketTitle(g):catalogueName(g))+'</h1>'
 const name=['pass','ad'].includes(g.category)&&g.draws.length===1&&g.draws[0].limitCount&&cycle(g.draws[0].resetType)?'<div class="gh-caption">'+title+frequency(g.draws[0])+'</div>':title
 const stamp=(term,s)=>s?'<div class="gh-time"><span>'+term+'</span><time>'+s.slice(0,10)+' <b>'+s.slice(11)+'</b></time></div>':''
 const d=stamp('开始',g.start)+stamp('结束',g.end)
 const times=d&&!compact&&!g.ticket.obtain?'<div class="gh-dates">'+d+'</div>':''
 const banner='<div class="gh-art">'+img(g.banner)+'</div>'
 return '<header class="recruit stack'+(compact?' coupon':'')+'"'+(g.banner?' style="--art:url('+g.banner+')"':'')+'>'+
   meta+banner+name+times+'</header>'
}
const block=(name,hint,body)=>`<section><div class="title"><h2>${name}</h2><span>${hint}</span></div><div class="body">${body}</div></section>`
function gradeMark(n){
 const label={2:'R',3:'SR',4:'SSR',10:'EX',20:'BD'}[n]
 if(!label)return n?'#'+n:''
 return `<span class="grade-art grade-${label}"><img src="assets/game/RarityIconCenter_${label}.png" alt="${label}"></span>`
}
function mix(g){
 const rarities=[...new Set(g.groups.filter(r=>kinds[r.kind]).map(r=>r.rarity))].sort((a,b)=>a-b)
 if(g.hideMix||!rarities.length)return ''
 const rows=rarities.map(i=>{
  const cells=Object.keys(kinds).map(k=>{
   const r=g.groups.find(x=>x.kind===k&&x.rarity===i)
   if(!r)return '<td colspan="2"></td>'
   if(!r.prob)return `<td class="card-count" colspan="2">${r.count} 张</td>`
   return `<td>${r.count} 张</td><td>${r.prob}</td>`
  }).join('')
  return `<tr><td>${gradeMark(i)}</td>${cells}</tr>`
 }).join('')
 const composition=g.groups.filter(r=>r.kind!=='Item'&&r.prob).reduce((value,r)=>value+parseFloat(r.prob),0)
 const last=g.minimum?`<tfoot><tr><td colspan="5"><div class="minimum">十连第 10 抽${gradeMark(3)}及以上</div></td></tr></tfoot>`:''
 const head='<thead><tr><th></th><th colspan="2">成员卡</th><th colspan="2">留影卡</th></tr></thead>'
 return block(g.items.length?'卡牌':'全池构成',g.items.length&&g.category!=='ticket'?Number(composition.toFixed(4))+'%':'','<table class="mix">'+head+'<tbody>'+rows+'</tbody>'+last+'</table>')
}
const colorName={Red:'红色',Blue:'蓝色',Green:'绿色',Yellow:'黄色',Purple:'紫色'}
function cardArt(p,placeholder=false){
 const art=p.kind+p.id
 const {attr,grade:rarity}=p
 const id=`<span class="art-code"><small>#</small>${p.id}</span>`
 const type=p.kind==='MemberCard'?'member':'support'
 return `<span class="frame ${type}" data-art="${art}" data-color="${attr}">
   ${p.src?img(p.src,'art-photo'):placeholder?'<span class="gl-missing">暂无图像</span>':''}${id}${rarity?img('assets/game/'+type+'-frame-'+rarity+'.png','art-border'):''}
   ${attr?`<img class="art-attr" src="assets/game/attr-${attr}.png" alt="${colorName[attr]}">`:''}
 </span>`
}
function card(p,showName=true){
 const caption=showName?`<figcaption class="${p.name.endsWith('！')?'end-mark':''}">${p.name}</figcaption>`:''
 return `<figure class="${p.kind}" data-id="${p.kind}${p.id}">${cardArt(p)}${caption}</figure>`
}
function showcase(g){
 if(!g.picks.length)return ''
 const both=g.picks.length===2&&g.picks[0][0].kind!==g.picks[1][0].kind
 const html=g.picks.map(group=>{
  const p=group[0],k=p.kind
  const rate=p.prob?'<b>每张 <strong>'+p.prob+'</strong></b>':''
  const grid=group.map(item=>card(item)).join('')
  const grade=p.up?gradeMark(p.rarity):''
  return `<div class="cast ${k}"><div class="sub"><b>${grade}${kinds[k]}</b>${rate}</div><div class="gallery">${grid}</div></div>`
 }).join('')
 return block('UP 卡','',`<div class="showcase ${both?'duet':'solo'}">${html}</div>`)
}
function priceRow(name,r,unit,many=false){
 const max=cap(r,many)
 return '<div class="price-row">'+name+'<b>'+r.cost+' <span>'+unit+'</span></b><span>'+max+'</span></div>'
}
function priceHead(title,kind){
 return '<div class="price-head '+kind+'"><h3>'+title+'</h3><span>单价</span><span>限换</span></div>'
}
function groupedPoints(goods,compact){
 const sets=new Map()
 for(const r of goods){
  const k=[r.kind,r.cost,r.limit,r.reset,r.count,r.grade,kinds[r.kind]?'':r.id].join('/')
  if(!sets.has(k))sets.set(k,[])
  sets.get(k).push(r)
 }
 const rows=Array.from(sets.values(),group=>{
  group.sort((a,b)=>a.id-b.id)
  const r=group[0],batch=r.count>1?' ×'+r.count:''
  if(compact){
   const type=r.kind==='MemberCard'?'point':'seal'
   const h='<div class="price-head '+type+'"><h3>'+(r.grade||'')+' '+kinds[r.kind]+batch+'</h3><span>'+r.cost+' 点</span><span>'+cap(r,group.length>1)+'</span></div>'
   return h+smallGrid(group,r.kind)
  }
  const art=kinds[r.kind]?'<div class="trade-pair">'+group.map(p=>cardArt(p)).join('')+batch+'</div>':
    '<div class="trade-item">'+img(r.src,'sticker')+'<span><b>#'+r.id+'</b>'+(r.kind==='Degree'?'装饰贴纸':r.name)+batch+'</span></div>'
  return priceRow(art,r,'点',group.length>1)
 })
 return (compact?'':priceHead('招募点数','point'))+rows.join('')
}
function ticketRows(goods){
 const ends=[...new Set(goods.map(r=>r.useBy))]
 const rows=goods.map(r=>{
  const name='<div class="trade-item">'+img(r.src)+'<span>'+(r.id?'<b>#'+r.id+'</b>':'')+r.name+(r.count>1?' ×'+r.count:'')+'</span></div>'
  return priceRow(name,r,'枚')+(ends.length>1?deadline(r.useBy):'')
 }).join('')
 return priceHead(img('assets/sp.png')+'SP 贴纸','seal')+rows+(ends.length===1?deadline(ends[0]):'')
}
function deadline(stamp){
 return stamp?'<div class="trade-end"><span>用券截止</span><time>'+stamp+'</time></div>':''
}
function exchange(g){
 if(!g.shops.length)return ''
 const ends=[...new Set(g.shops.map(s=>s.end))]
 const hint=ends.length===1&&ends[0]?'截止 '+ends[0]:''
 const rows=g.shops.map(s=>(ends.length>1&&s.end?'<div class="trade-end">截止 '+s.end+'</div>':'')+
   (s.points?groupedPoints(s.goods,g.compactShop):ticketRows(s.goods))).join('')
 return block(g.compactShop?'招募点数兑换':'兑换',hint,'<div class="trade'+(g.compactShop?' other-store':'')+'">'+rows+'</div>')
}
function eventStamp(key,value){
 if(!value)return ''
 return '<div class="event-stamp"><span>'+key+'</span><time>'+value.slice(0,10)+' <b>'+value.slice(11)+'</b></time></div>'
}
function related(item){
 const label='<h3><b>#'+item.id+'</b><span>'+item.title+'</span></h3>'
 const dates='<div class="event-dates">'+eventStamp('开始',item.start)+eventStamp('结束',item.end)+'</div>'
 return block('关联活动','','<div class="event-layout">'+img(item.banner,'banner')+label+dates+'</div>')
}
function campaign(g){
 const t=g.ticket
 const periods=[['活动结束',t.obtain],['活动券截止',g.end]].filter(pair=>pair[1])
 const dates='<div class="campaign-until">'+periods.map(([k,s])=>'<div><span>'+k+'</span>'+fmtStamp(s)+'</div>').join('')+'</div>'
 const n=t.reward==null?'':'<strong>'+t.reward+' 张</strong>'
 const source='<div class="ticket-get"><div class="ticket-badge">'+img(t.src)+n+'</div><span>'+t.label+'</span></div>'
 return '<div class="campaign">'+source+dates+'</div>'
}
function fmtStamp(stamp){
 return '<time>'+stamp.slice(0,10)+' <b>'+stamp.slice(11)+'</b></time>'
}
function ticketPeriod(label,t){
 if(!t.start&&!t.end)return ''
 const dates=(t.start?fmtStamp(t.start):'')+'<span>—</span>'+(t.end?fmtStamp(t.end):'')
 return '<div class="ticket-period"><span>'+label+'</span>'+dates+'</div>'
}
function ticketBand(g){
 const t=g.ticket
 if(t.obtain)return campaign(g)
 if(t.id){
  const cost=g.draws.map(d=>'<span>'+d.price+' 券 '+d.drawCount+' 抽</span>').join('')
  return '<div class="ticket-stack"><div class="ticket-get"><div class="ticket-badge">'+img(t.src)+
    '<span>#'+t.id+'</span></div><div class="obtain">'+cost+'</div></div></div>'
 }
 if(!t.sale&&!t.deals?.length)return ''
 const rows=[...t.deals,...(t.sale?[null]:[])].map(deal=>{
  const title=deal?img('assets/sp.png')+'SP 贴纸交换所':t.name
  const limit=deal?.limit?'限换 '+cap(deal):'不限次'
  const token='<div class="obtain"><span>'+title+'</span>'+(deal?'<b>'+deal.cost+' 枚</b><span>'+limit+'</span>':'')+'</div>'
  const d=g.draws.length===1?g.draws[0]:null
  const how='<div class="ticket-badge">'+img(t.src)+(deal&&d?'<span>'+d.price+' 券 '+d.drawCount+' 抽</span>':'')+'</div>'
  return '<div class="ticket-get">'+how+token+'</div>'+ticketPeriod(deal?'兑换':'销售',deal||t.sale)
 }).join('')
 return '<div class="ticket-stack">'+rows+ticketPeriod('用券',g)+'</div>'
}
function smallGrid(cards,kind){
 return `<div class="compact ${kind==='MemberCard'?'portrait':'wide'}">${cards.map(p=>card(p,false)).join('')}</div>`
}
function rest(g){
 return g.rest.map(cards=>{
  const first=cards[0]
  return block((g.picks.length?'其他 ':'')+(first.grade||'')+' '+kinds[first.kind],cards.length+' 张',smallGrid(cards,first.kind))
 }).join('')
}
function adLoot(g){
 const share=g.groups.find(r=>r.kind==='Item')
 const rewards=g.items
 const same=rewards.length>1&&rewards[0].prob&&rewards.every(p=>p.prob===rewards[0].prob)
 const label=same?'<span class="each">每种 '+rewards[0].prob+'</span>':''
 const rows=rewards.map(p=>'<div>'+img(p.src)+'<b>'+p.name+'</b><div>×'+p.quantity+'</div>'+(same?'':'<strong>'+p.prob+'</strong>')+'</div>').join('')
 return block('道具',label+'<strong>'+(share?.prob||'')+'</strong>','<div class="items">'+rows+'</div>')
}
function detail(g){
 const odds=g.items.length?'<div class="odds">'+mix(g)+adLoot(g)+'</div>':mix(g)
 return recruitHeader(g)+ticketBand(g)+showcase(g)+rest(g)+odds+exchange(g)+g.events.map(related).join('')
}
function catalogueName(g){
 // Keep a proper name, the kind of ticket, or a birthday year together where the row allows it.
 return g.title.replace(/^[^\s]+\s+Happy Birthday|[^～\n]+～[^～\n]+～|SP贴纸交换所招募券专用|(?:PickUp\s+)?SSR(?:成员|留影)?必得券招募|SR及以上必得券招募|(?:Happy Birthday|生日快乐)|26-27\s*招募|Ave Mujica|Lumières? de Noël|Pick Up招募|期间限定|公开纪念/g,s=>'<span>'+s+'</span>')
}
function poolStamp(kind,stamp){
 if(!stamp)return ''
 return '<div class="gl-time"><span>'+kind+'</span><time datetime="'+stamp.replaceAll('/','-').replace(' ','T')+view.utcOffset+'">'+stamp.slice(0,10)+' <b>'+stamp.slice(11)+'</b></time></div>'
}
function poolLine(g){
 const full=g.state==='开放中'
 const tag=g.limited?'<span class="gl-limit">限定</span>':''
 const picks=g.picks?.length?'<div class="gl-picks"><b>UP</b>'+g.picks.map(p=>cardArt(p,true)).join('')+'</div>':''
 const art='<div class="gl-art">'+img(g.banner)+'</div>'
 const status=g.state&&g.state!=='时间未确认'?'<span class="gl-status">'+g.state+'</span>':''
 const identity='<div class="gl-identity"><b>#'+g.id+'</b><span>'+g.type+'</span>'+tag+status+'</div>'
 const name='<h2>'+catalogueName(g)+'</h2>'
 const times=poolStamp('开始',g.start)+poolStamp('结束',g.end)
 return '<article class="gl-line'+(full?' open':'')+'" data-pool="'+g.id+'">'+
   art+'<div class="gl-info">'+identity+name+(times?'<div class="gl-calendar">'+times+'</div>':'')+'</div>'+picks+'</article>'
}
function poolIndex(entries){
 const name=view.heading
 return '<div class="gl-title"><h1>'+name+'</h1><span>'+entries.length+' 池</span><span class="gl-srv">'+view.server+' '+view.zone+'</span></div>'+entries.map(poolLine).join('')
}
const pool=view.detail
sheet.className=view.list?'directory':'pool '+pool.category+(pool.rest.length?' roster':'')+
  (pool.campaign?' campaign-pool':'')+(pool.compactShop?' point-pool':'')
sheet.innerHTML=view.list?poolIndex(view.entries):detail(pool)
if(view.dateLabel)sheet.querySelector('h1').insertAdjacentHTML('beforeend','<span class="query-date">'+view.dateLabel+'</span>')
for(const note of view.missing||[])sheet.insertAdjacentHTML('beforeend','<div class="query-missing">'+note+'</div>')
renderLabels(sheet,view.locale)
