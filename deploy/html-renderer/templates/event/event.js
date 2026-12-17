const view = readSheet()
const photo=(src,alt='',cls='')=>src ? `<img src="${src}" alt="${alt}" class="${cls}">`:'<span class="unknown">暂无图像</span>'
const idTag=id=>`<b class="id">#${id}</b>`
const badge=v=>!v?'':`<span class="state ${v==='进行中'?'on':''}">${v || '状态未知'}</span>`
const logo=b=>b.src?photo(b.src,b.label,'band band'+b.id):'<span>'+b.label+'</span>'
const orb=(src,label)=>photo(src,label,'orb')
function activityHeader(e){
 const server=e.server
 const status=e.status&&e.status!=='时间窗内'?badge(e.status):''
 const mark=(label,s)=>'<div class="epoch"><span>'+label+'</span>'+(s?'<time>'+s.slice(0,10)+' <b>'+s.slice(11)+'</b></time>':'<span>时间未知</span>')+'</div>'
 return '<header class="summary">'+
 '<div class="keyart">'+photo(e.banner,e.originalTitle,'banner')+'</div>'+
 '<div class="identity"><h1 lang="'+(e.title===e.originalTitle?'ja':'zh-Hans')+'">'+e.title+'</h1>'+
 '<div class="spec"><strong>'+e.mode+'</strong>'+idTag(e.id)+'<span class="zone">'+server+' '+e.zone+'</span>'+status+'</div></div>'+
 '<div class="range">'+mark('活动开始',e.start)+mark('活动结束',e.end)+'</div></header>'
}
// A column stands for one complete rank curve. Card, band and color effects stay distinct.
function bonusColumns(groups){
 const columns=new Map()
 let serial=0
 for(const group of groups)for(const row of group.rows){
  const kind=row.target.endsWith('Card')?'card':row.target
  const axis=row.values
  const key=kind+':'+(axis.length===5&&axis.every(Number.isFinite)?axis.join('/'):'unknown'+(++serial))
  let column=columns.get(key)
  if(!column){
   column={kind,values:axis,slots:{}}
   columns.set(key,column)
  }
  const slot=column.slots[group.kind]??=[]
  for(const t of row.items)if(!slot.some(x=>x.id===t.id))slot.push(t)
 }
 const order={card:0,band:1,attribute:2}
 return [...columns.values()].sort((a,b)=>order[a.kind]-order[b.kind]||b.values[4]-a.values[4])
}
function columnSets(cols){
 if(cols.length<=4)return [cols]
 const cards=cols.filter(g=>g.kind==='card'),shared=cols.filter(g=>g.kind!=='card')
 const split=items=>{
   const parts=[]
   for(let i=0;i<items.length;){
    const n=Math.ceil((items.length-i)/Math.ceil((items.length-i)/4))
    parts.push(items.slice(i,i+n));i+=n
   }
   return parts
 }
 if(cards.length>1&&shared.length>1)return [...split(cards),...split(shared)]
 return split(cols)
}
function scoreBody(e){
 const cols=bonusColumns(e.groups)
 const topItems=(kind,group,items)=>{
  if(!items.length)return ''
  if(kind==='band')return items.map(logo).join('')
  if(kind==='attribute')return items.map(a=>'<span class="attribute">'+orb(a.src,a.label)+a.label+'色</span>').join('')
  return items.map(t=>{
    if(t.kind===group.kind)return cardFace(t)
    return '<figure>'+photo(t.src)+'<figcaption>#'+t.id+'</figcaption></figure>'
  }).join('')
 }
 if(!cols.length)return ''
 const pieces=columnSets(cols).map(set=>{
  const tracks=set.map(c=>{
   const n=Math.max(0,...Object.values(c.slots).map(a=>a.length))
   const weight=c.kind==='card'?(n>1?18:10):c.kind==='band'?10:8
   return 'minmax(0,'+weight+'fr)'
  })
  const markers=e.groups.map((g,i)=>'<div class="fx-type '+g.kind+'" style="grid-row:'+(i+1)+';grid-column:1"><strong>'+
    (g.kind==='member'?'成员卡':g.kind==='support'?'留影卡':'加成')+'</strong><span>'+(g.caption||g.benefit+'、战力')+'</span></div>').join('')
  const subjects=set.map((col,i)=>{
    const rows=e.groups.map(g=>col.slots[g.kind]||[])
    const common=col.kind!=='card'&&rows[0].length&&rows.every(row=>row.length===rows[0].length&&row.every(t=>rows[0].some(x=>x.id===t.id)))
    return rows.map((items,r)=>{
     if(common&&r)return ''
     const lane=common?'1 / -1':r+1
     const group=e.groups[r]
     return '<div data-class="'+(common?'both':group.kind)+'" class="fx-target '+col.kind+'" style="grid-column:'+(i+2)+';grid-row:'+lane+'">'+topItems(col.kind,group,items)+'</div>'
    }).join('')
  }).join('')
  const levels=Array.from({length:5},(_,i)=>'<div class="fx-row"><b class="fx-tier">'+(i+1)+' 档</b>'+
    set.map(c=>'<span class="fx-value">'+(c.values[i]==null?'未知':'<small>+</small><b>'+c.values[i]+'</b><small>%</small>')+'</span>').join('')+'</div>').join('')
  return '<div class="effects" data-n="'+set.length+'" style="--count:'+set.length+';--tracks:'+tracks.join(' ')+';--lanes:'+e.groups.length+'">'+
   '<div class="fx-head">'+markers+subjects+'</div>'+levels+'</div>'
 })
 return pieces.join('')
}
function rewards(items){
 const bySource=new Map()
 for(const item of items){
  if(!bySource.has(item.source))bySource.set(item.source,[])
  bySource.get(item.source).push(item)
 }
 const prize=t=>t.kind?cardFace(t):photo(t.src,t.label,'sticker')
 const boxes=Array.from(bySource,([name,group])=>'<div class="source"><span>'+name+'</span><div class="loot">'+group.map(prize).join('')+'</div></div>')
 if(!boxes.length)return ''
 return '<section class="spoils"><h2>活动奖励</h2><div class="prizes">'+boxes.join('')+'</div></section>'
}
function playlistTrack(t){
 const moved=t.event&&t.regular&&t.event!==t.regular
 const palette={'1':'红色','2':'蓝色','3':'绿色','4':'黄色','5':'紫色'}
 const token=src=>orb(src,palette[src.match(/type(\d+)\.png/)?.[1]]||'属性')
 const a=(moved?token(t.regular)+'<i>→</i>':'')+(t.event?token(t.event):'')
 const info='<div class="tune"><strong lang="ja">'+t.title+'</strong>'+idTag(t.id)+'</div>'
 const names=['EASY','NORMAL','HARD','EXPERT']
 const levels='<div class="grades">'+['ez','nm','hd','ex'].map((k,i)=>{
  const n=t.levels?.[i]??'未知'
  return '<div aria-label="'+names[i]+' '+n+'" class="'+k+'">'+n+'</div>'
 }).join('')+'</div>'
 return '<div class="track short">'+photo(t.cover,t.title,'cover')+'<div class="song">'+info+'<div class="types">'+a+'</div></div>'+levels+'</div>'
}
function linkedPool(p){
 const title=p.title.split(/\s+/u).map(s=>'<span>'+s+'</span>').join(' ')
 const period=(term,value)=>'<div class="pool-time"><span>'+term+'</span>'+(value?'<time>'+value.slice(0,10)+' <b>'+value.slice(11)+'</b></time>':'<span>时间未知</span>')+'</div>'
 return '<div class="linked">'+(p.banner?photo(p.banner,p.title,'banner'):'<span class="banner unknown">暂无图像</span>')+
  '<div class="pool-name"><div class="variation">'+(p.id?idTag(p.id):'')+'<span>'+p.category+'</span></div><strong lang="'+(/[ぁ-ヿ]/u.test(p.title)?'ja':'zh-Hans')+'">'+title+'</strong></div>'+
  '<div class="window">'+period('开始',p.start)+period('结束',p.end)+'</div></div>'
}
function detail(e){
 const trial=e.mode==='演出试炼'
 return `${activityHeader(e)}
 <section class="scores modern">${e.tables.length?'<h2>活动加成</h2>'+e.tables.map(groups=>scoreBody({groups})).join(''):''}</section>
 ${rewards(e.rewards)}
 ${e.tracks.length?`<section class="playlist"><h2>${trial?'试炼':'挑战'}曲</h2>
 <div class="songs">${e.tracks.map(playlistTrack).join('')}</div></section>`:''}
 ${e.pools.length?`<section class="linked-pools adjacent"><h2>关联卡池 <span>${e.zone}</span></h2>${e.pools.map(linkedPool).join('')}</section>`:''}`
}
function eventDate(s){
 if(!s)return '<span>时间未知</span>'
 return '<time datetime="'+s.replaceAll("/","-").replace(" ","T")+view.utcOffset+'">'+s.slice(0,10)+'<b>'+s.slice(11)+'</b></time>'
}
function percent(n){
 return '<strong class="rate"><span>+</span>'+n+'<span>%</span></strong>'
}
function cardFace(c){
 const label=(c.kind==='member'?'成员卡':'留影卡')+' #'+c.id+' '+c.rarity
 return '<div class="mini '+c.kind+'" data-digits="'+String(c.id).length+'" data-card="'+c.id+'" data-rarity="'+c.rarity+'">'+
  (c.src?photo(c.src,label,'art'):'')+
  '<div class="num"><span>#</span>'+c.id+'</div>'+
  (c.rarity?photo('assets/cards/'+c.kind+'-frame-'+c.rarity+'.png','','rim'):'')+
  (c.attr?photo('assets/cards/attr-'+c.attr+'.png',({Red:'红',Blue:'蓝',Green:'绿',Yellow:'黄',Purple:'紫'})[c.attr],'mark'):'')+
  '</div>'
}
// A source and its actual bonus stay together. The two card shapes may wrap independently.
function cardGroups(items, source){
 const groups=new Map()
 for(const c of items){
  const label=source||c.origin||(c.kind==='member'?'PT':'徽章兑换')
  const key=label+'-'+c.bonus
  if(!groups.has(key))groups.set(key,{label,rate:c.bonus,member:[],support:[]})
  groups.get(key)[c.kind].push(c)
 }
 return Array.from(groups.values(),g=>{
  const photos=[g.member,g.support].filter(v=>v.length).map(list=>'<div class="family">'+list.map(cardFace).join('')+'</div>').join('')
  return '<div class="lot"><div class="cap">'+g.label+(g.rate==null?'':percent(g.rate))+'</div><div class="strip">'+photos+'</div></div>'
 }).join('')
}
function cardLine({featured,rewards}){
 const picked=cardGroups(featured,'当期精选'),earned=cardGroups(rewards)
 if(!picked&&!earned)return ''
 return '<div class="related">'+(picked?'<div class="picked">'+picked+'</div>':'')+
  (earned?'<div class="earned">'+earned+'</div>':'')+'</div>'
}
function booster(items,cls,make,rate){
 if(!items.length)return ''
 return '<div class="'+cls+'">'+items.map(make).join('')+(rate==null?'':percent(rate))+'</div>'
}
function issue(r){
 const title=r.title,cards=r.cards
 const boost=r.boosters.map(b=>booster(b.items,b.type,b.type==='logos'?logo:a=>orb(a.src,a.label),b.rate)).join('')
 const bonuses=boost?'<div class="boost">'+boost+'</div>':''
 const date=(v,k)=>'<div class="when"><span>'+k+'</span>'+eventDate(v)+'</div>'
 const times='<div class="schedule">'+date(r.start,'开始')+date(r.end,'结束')+'</div>'
 const words='<div class="meta">'+idTag(r.id)+'<span>'+r.mode+'</span><span class="region">'+r.server+' <span>'+r.zone+'</span></span>'+badge(r.status)+'</div>'+
  '<strong class="eventname" lang="'+(title===r.originalTitle?'ja':'zh-Hans')+'">'+title+'</strong>'
 return '<article class="'+(r.status==='进行中'?'active':'')+'" data-id="'+r.id+'"><div class="intro">'+
  '<div class="front">'+photo(r.banner,r.title,'banner')+bonuses+'</div><div class="desc">'+words+times+'</div></div>'+cardLine(cards)+'</article>'
}
function listing(scene){
 const entries=scene.entries
 return '<div class="listhead"><h1>'+scene.heading+'</h1><b>'+entries.length+' 期</b></div>'+entries.map(e=>issue(e)).join('')
}
const main=document.querySelector('main')
if(view.list)main.className='list'
main.innerHTML=view.list?listing(view):detail(view.detail)
if(view.dateLabel)main.querySelector('h1').insertAdjacentHTML('beforeend','<span class="query-date">'+view.dateLabel+'</span>')
for(const note of view.missing||[])main.insertAdjacentHTML('beforeend','<div class="query-missing">'+note+'</div>')
renderLabels(main,view.locale)
