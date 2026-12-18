'use strict';
const page=window.__TAKI__,e=page.event
const {zone,region}=page, pad=n=>String(n).padStart(2,'0')
const hour=3600000, day=24*hour
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const fmt=v=>v==null?'—':(typeof v==='string'?BigInt(v):v).toLocaleString('en-US')
const sign=v=>v>0?'plus':v<0?'minus':'flat'
const delta=v=>v==null?'<span></span>':'<span class="'+sign(v)+'">'+(v>0?'+':v<0?'−':'')+fmt(typeof v==='string'?v.replace(/^-/,''):Math.abs(v))+'</span>'
function time(ms,type='short'){
  const d=new Date(ms+zone*hour), date=pad(d.getUTCMonth()+1)+'/'+pad(d.getUTCDate()), clock=pad(d.getUTCHours())+':'+pad(d.getUTCMinutes())
  if(type==='date')return date
  if(type==='clock')return clock
  if(type==='tick')return date+' '+clock
  return (type==='long'?d.getUTCFullYear()+'/':'')+date+' '+clock+':'+pad(d.getUTCSeconds())
}
function place(p,r,withTie){
 const rank=r.rank
 const medal=[null,'ImageRanking1st','ImageRanking2ng','ImageRanking3rd'][rank]
 const icon=medal?'<img alt="第 '+rank+' 名" class="medal" src="assets/'+medal+'.png">':''
 const tie=withTie&&rank!=null&&rank!==p?'<small>并列</small>':''
 const label=medal?'':'<span>T'+fmt(rank??p)+'</span>'
 return '<span class="slot" data-position="'+p+'">'+icon+label+tie+'</span>'
}
function growth(kind,level,rank){
 const known=Number.isInteger(level)&&level>0
 const badge=Number.isInteger(rank)&&rank>=0&&rank<=5
 const src='assets/deck/'+(kind==='m'?'CardRank':'snaplimit_')+rank+'.png'
 return (known?'<span class="cardLv">Lv.'+level+'</span>':'')+
   (badge?'<img class="growth" src="'+src+'" alt="'+rank+'">':'')
}
function stampCard(meta,k){
 const type=k==='m'?'member':'support'
 if(!meta)return '<span class="pic '+k+' empty" aria-label="该位置未提供卡牌"></span>'
 const bits=growth(k,meta.level,meta.rank)
 const image=meta.art?'<img class="photo" src="'+esc(meta.art)+'" alt="">':'<span class="fallback">#'+esc(meta.id)+'</span>'
 const rim=meta.rarity?'<img class="rim" src="assets/deck/'+type+'-frame-'+esc(meta.rarity)+'.png" alt="">':''
 const mark=meta.attr?'<img class="attr" src="assets/attr-'+esc(meta.attr)+'.png" alt="">':''
 return '<span class="pic '+k+'" data-card="'+k+esc(meta.id)+'">'+image+rim+mark+bits+'</span>'
}
function lineup(cards){
 if(!cards.length)return ''
 return '<div class="roster">'+['m','s'].map(k=>'<div class="deck '+(k==='m'?'members':'supports')+'">'+
    cards.map(pair=>stampCard(pair[k==='m'?'member':'support'],k)).join('')+'</div>').join('')+'</div>'
}
function portrait(favorite){
 if(!favorite?.art)return ''
 const rim=favorite.rarity?'<img class="frame" src="assets/deck/member-frame-'+esc(favorite.rarity)+'.png" alt="">':''
 const attr=favorite.icon?'<img class="sigil" src="'+esc(favorite.icon)+'" alt="">':favorite.attr?'<img class="sigil" src="assets/attr-'+esc(favorite.attr)+'.png" alt="">':''
 return '<span class="face"><img src="'+esc(favorite.art)+'" class="art" alt="">'+rim+attr+growth('m',favorite.level,favorite.rank)+'</span>'
}

// Each board has its own clock and scale. Rows never borrow data from a different song or league.
function header(){
 const mark=(label,ms)=>{
   if(!ms)return ''
   const t=time(ms,'long')
   return '<div class="epoch"><span>'+label+'</span><time>'+t.slice(0,10)+' <b>'+t.slice(11,16)+'</b></time></div>'
 }
 const src=e.banner||page.logo
 const image=src?'<img class="banner" src="'+esc(src)+'" alt="">':''
 const kind=page.arena?'激奏舞台':'挑战演出'
 const number=page.arena?'第 '+e.id+' 赛季':'#'+esc(e.id)
 const extra=[page.filter,page.pages].filter(Boolean).map(t=>'<span class="filter">'+esc(t)+'</span>').join('')
 return '<header class="mast">'+image+'<div class="identity"><h1>'+esc(e.title)+'</h1>'+
   '<div class="spec"><strong>'+kind+'</strong><b>'+number+'</b><span>'+esc(region)+' '+esc(page.timezone)+'</span>'+
   '<span class="'+(e.active?'plus':'')+'">'+esc(e.state)+'</span>'+extra+'</div></div>'+
   '<div class="range">'+mark(page.arena?'赛季开始':'活动开始',e.start)+mark(page.arena?'赛季结束':'活动结束',e.end)+'</div></header>'
}
function arenaHeader(){
 const mark=page.logo?'<img src="'+esc(page.logo)+'" alt="'+esc(e.title)+'">':'<b>'+esc(e.title)+'</b>'
 const where=[region,page.timezone,page.filter].filter(Boolean).map(esc).join('　')
 const labels=page.labels.map(([k,v])=>'<span>'+esc(k)+' <b>'+esc(v)+'</b></span>').join('')
 return '<header class="stage"><div>'+mark+'<h1>'+esc(page.title)+'</h1><strong>第 '+e.id+' 赛季</strong>'+
    '<span>'+where+'</span></div><div class="labels">'+labels+'</div></header>'
}
function apPlot(data){
 const points=data.points
 const start=points[0][0], end=points.at(-1)[0]
 let low=Infinity,high=-Infinity
 for(const [,v] of points){low=Math.min(low,v);high=Math.max(high,v)}
 const step=Math.max(1,(high-low)/4), power=10**Math.floor(Math.log10(step))
 const unit=([1,2,5].find(n=>n*power>=step)||10)*power
 low=Math.floor(low/unit)*unit; high=Math.ceil(high/unit)*unit
 if(high===low){high+=unit;low=Math.max(0,low-unit)}
 const x=t=>end===start?861:Math.round(201+(t-start)*1320/(end-start))
 const y=v=>Math.round(34+363*(high-v)/(high-low))
 const axes=[]
 for(let tick=0;tick<=Math.round((high-low)/unit);tick++){
   const value=low+tick*unit,py=y(value)
   axes.push('<path d="M201 '+py+'H1521" stroke="#454963" stroke-width="2"/>'+
     '<text x="168" y="'+(py+10)+'" text-anchor="end">'+fmt(value)+'</text>')
 }
 const elapsed=end-start
 const intervals=Math.min(5,Math.ceil(elapsed/60000))
 for(let i=0;i<=intervals;i++){
   const t=start+Math.round(i*elapsed/Math.max(1,intervals))
   const label=time(t,elapsed>2*day?'date':'clock')
   axes.push('<text x="'+x(t)+'" y="464" text-anchor="middle">'+label+'</text>')
 }
 const parts=data.segments.map(([a,b])=>{
   const part=points.slice(a,b)
   const left=x(part[0][0]),right=x(part.at(-1)[0])
   if(part.length===1)return '<circle cx="'+left+'" cy="'+y(part[0][1])+'" r="6" fill="'+data.color+'"/>'
   const line=part.map(([t,v])=>x(t)+','+y(v)).join(' ')
   return '<polygon points="'+left+',397 '+line+' '+right+',397" fill="'+data.color+'" opacity=".065"/>'+
     '<polyline points="'+line+'" stroke="'+data.color+'" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
 }).join('')
 const [t,last]=points.at(-1)
 return '<div class="ap-plot"><h2>'+esc(data.title)+'<span>'+esc(data.range)+'</span></h2>'+
   '<svg viewBox="0 0 1620 490">'+axes.join('')+parts+
   '<circle cx="'+x(t)+'" cy="'+y(last)+'" r="13" stroke="#1b1a33" stroke-width="4" fill="'+data.color+'"/></svg></div>'
}
function boardTitle(b){
 if(page.arena)return ''
 const song=b.song, positions=page.positions
 const extent=page.mode==='near'?'T'+page.selection+' 附近':page.mode==='list'?'T'+positions[0]+'–T'+positions.at(-1):''
 const jacket=song?.cover?'<img src="'+esc(song.cover)+'" alt="">':''
 const sub=song?['单曲榜','#'+esc(song.id),esc(song.band||'')].join(' '):extent
 const title='<div class="board-key">'+jacket+'<div><h2>'+esc(page.arena?'激奏榜线':b.title)+'</h2>'+
   (sub?'<span class="cap">'+sub+'</span>':'')+'</div></div>'
 const note=(label,t)=>t?'<span class="when">'+esc(label)+'<time>'+t+'</time></span>':''
 const first=Math.min(...b.rows.map(r=>r.gains.findIndex(v=>v!=null)).filter(k=>k>=0))
 const step=b.step===day?'每日':b.step===hour/2?'每 30 分钟':'每 2 小时'
 const gain=page.arena?' AP 变化':'涨分'
 const range=Number.isFinite(first)&&b.step&&b.endAt?
   time(b.endAt-(12-first)*b.step,b.step===day?'date':'clock')+'–'+time(b.endAt,b.step===day?'date':'clock'):''
 const stamp=b.observed?(b.observedFrom?time(b.observedFrom,'tick')+'–'+time(b.observed,'clock'):time(b.observed,'tick')):''
 return '<div class="board">'+title+note('名次对比',b.priorStamp&&time(b.priorStamp,'tick'))+
   note(step+gain,range)+note(b.status||'观测于',stamp)+(b.status&&!stamp?'<span class="when">'+esc(b.status)+'</span>':'')+'</div>'
}
function rankCell(r){
 const d=r.previous!=null&&r.rank!=null?r.previous-r.rank:null
 const move=r.entry||(d==null?'':d>0?'↑'+d:d<0?'↓'+(-d):'→')
 const tone=r.entry?'arrival':d?sign(d):'flat'
 return '<div class="rail">'+place(r.position,r,true)+(move?'<span class="move '+tone+'">'+esc(move)+'</span>':'')+'</div>'
}
function bars(gains,scale,negative){
 const baseline=negative?50:0
 const html=gains.map(n=>{
   if(n==null)return '<i></i>'
   const height=n===0?6:Math.max(8,Math.abs(n)/scale*(100-baseline))
   return '<i class="'+sign(n)+'" style="height:'+height+'%;bottom:'+(n<0?baseline-height:baseline)+'%"></i>'
 }).join('')
 return '<div class="streak">'+html+'</div>'
}
function board(b){
 const gains=b.rows.flatMap(r=>r.gains).filter(n=>n!=null)
 const scale=Math.max(1,...gains.map(n=>Math.abs(n)))
 const negative=gains.some(n=>n<0)
 const hasFolio=b.rows.some(r=>r.thumbnail)
 const hasDeck=b.rows.some(r=>r.cards.length)
 const rows=b.rows.map(r=>{
   const chosen=page.mode==='near'&&r.position===page.selection
   const daily=page.arena&&(page.mode==='overview'||(page.mode==='detail'&&b.rows.length===1))
   const gap=r.gap===0?'<span class="flat">'+(daily?'持平':'同分')+'</span>':delta(r.gap)
   const val=(r.abnormal?'<small>异常</small> ':'')+fmt(r.score)
   const pid=r.profileId?'<span class="pid">ID '+esc(r.profileId)+'</span>':''
   const traits=(r.playerLevel?'<span>等级 '+r.playerLevel+'</span>':'')+(!page.arena&&r.totalPower?'<span>综合力 '+fmt(r.totalPower)+'</span>':'')
   const old=r.previous?'<span>原 <b>T'+r.previous+'</b></span>':''
   const best=r.best?'<span>最高 <b class="'+(r.best===r.rank?'plus':'')+'">T'+r.best+'</b></span>':''
   const photo=portrait(r.favorite)||(r.favorite?.id?'<span class="face missing">#'+r.favorite.id+'</span>':'')
   const folio=r.thumbnail?'<img class="folio" alt="" src="'+esc(r.thumbnail)+'">':''
   return '<div class="entry'+(chosen?' target':'')+'" data-p="'+r.position+'">'+rankCell(r)+
     '<div class="record">'+photo+'<span class="name" dir="auto">'+esc(r.name||'')+'</span>'+pid+
     '<div class="traits">'+traits+'</div><div class="local">'+old+best+'</div></div>'+folio+
     '<div class="values"><span class="score">'+val+'</span><div class="gap">'+gap+'</div>'+
     bars(r.gains,scale,negative)+'</div>'+lineup(r.cards)+'</div>'
 }).join('')
 return '<section class="'+(hasFolio?'folios ':'')+(hasDeck?'decks':'')+'">'+boardTitle(b)+rows+'</section>'
}
async function renderRanking(main){
 main.className='broad standings cols-'+page.columns+(page.dense?' dense':'')+(page.arena?' arena':'')
 if(page.arena)main.style.setProperty('--band',page.color)
 main.innerHTML=(page.arena?arenaHeader():header())+page.boards.map(board).join('')+
    (page.plots||[]).map(apPlot).join('')+page.notes.map(t=>'<p class="notice">'+esc(t)+'</p>').join('')
 await document.fonts.ready
 const nodes=[...main.querySelectorAll('.name,.pid,.traits,.local,.score,.gap,h2,.rail .slot,.move')]
 // One read pass followed by one write pass, even for a complete 400-player sheet.
 const fits=nodes.filter(n=>n.scrollWidth>n.clientWidth+1).map(n=>[n,parseFloat(getComputedStyle(n).fontSize)*n.clientWidth/n.scrollWidth])
 for(const [n,k] of fits)n.style.fontSize=Math.max(22,k-.5)+'px'
 await document.fonts.ready
}
const main=document.querySelector('main')
window.takiReady=page.mode==='watch'?renderWatch(main):renderRanking(main)
