'use strict';
const page=window.__TAKI__,e=page.event
const {zone,region}=page, pad=n=>String(n).padStart(2,'0')
const hour=3600000, day=24*hour
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const fmt=v=>v==null?'—':(typeof v==='string'?BigInt(v):v).toLocaleString('en-US')
const sign=v=>v>0?'plus':v<0?'minus':'flat'
const delta=v=>v==null?'<span></span>':'<span class="'+sign(v)+'">'+(v>0?'+':v<0?'−':'')+fmt(typeof v==='string'?v.replace(/^-/,''):Math.abs(v))+'</span>'
const fixedTones=new Map([
  [1,'#ffd681'],[2,'#ff91b5'],[3,'#bdadff'],[10,'#80caff'],[50,'#76e3d2'],
  [100,'#ffab83'],[200,'#dda5e9'],[500,'#b4c5ff'],[1000,'#d2e9a1']
])
function assignTones(positions){
  const used=new Set(positions.map(p=>fixedTones.get(p)))
  const free=[...fixedTones.values()].filter(tone=>!used.has(tone))
  const tones=new Map()
  for(const p of positions){
    const tone=fixedTones.get(p)??free.shift()
    tones.set(p,tone||'#eceafa')
  }
  return tones
}
const tones=assignTones(page.mode==='overview'||page.mode==='detail'?page.positions:[])
const color=p=>tones.get(p)
function time(ms,type='short'){
  const d=new Date(ms+zone*hour), date=pad(d.getUTCMonth()+1)+'/'+pad(d.getUTCDate()), clock=pad(d.getUTCHours())+':'+pad(d.getUTCMinutes())
  if(type==='date')return date
  if(type==='clock')return clock
  if(type==='tick')return date+' '+clock
  return (type==='long'?d.getUTCFullYear()+'/':'')+date+' '+clock+':'+pad(d.getUTCSeconds())
}
function header(){
  const title=e.title
  const mark=(label,ms)=>{
    if(ms==null)return ''
    const t=time(ms,'long')
    return '<div class="epoch"><span>'+label+'</span><time>'+t.slice(0,10)+' <b>'+t.slice(11,16)+'</b></time></div>'
  }
  const image=e.banner?'<div class="keyart"><img class="banner" src="'+esc(e.banner)+'" alt=""></div>':''
  return '<div class="top"><header class="mast">'+image+
  '<div class="identity"><h1 lang="zh-Hans">'+esc(title)+'</h1>'+
  '<div class="spec"><strong>挑战演出</strong><b class="id">#'+esc(e.id)+'</b><span class="zone">'+esc(region)+' '+esc(page.timezone)+'</span><span class="state'+(e.active?' on':'')+'">'+esc(e.state)+'</span></div></div>'+
  '<div class="range">'+mark('活动开始',e.start)+mark('活动结束',e.end)+'</div></header></div>'
}
function boardTitle(b){
  const song=b.song
  const cover=song?.cover||''
  const jacket=cover?'<img src="'+cover+'" alt="">':''
  const title=song?jacket+'<div><h2 lang="ja">'+esc(song.title)+'</h2><div class="cap">单曲榜<span>#'+esc(song.id)+'</span></div></div>':'<h2>总榜</h2>'
  const status=b.status?'<span class="stamp">'+esc(b.status)+'</span>':''
  return '<div class="board '+(song?'track'+(cover?'':' text-only'):'total')+'"'+(cover?' style="--cover:url('+cover+')"':'')+'>'+title+status+'</div>'
}

function place(p,r,withTie){
  const medal=[null,'ImageRanking1st','ImageRanking2ng','ImageRanking3rd'][r.rank]
  const icon=medal?'<img alt="第 '+r.rank+' 名" class="medal" src="assets/'+medal+'.png">':''
  const tie=withTie&&r.rank>3&&r.rank!==p?'<small>并列 '+fmt(r.rank)+'</small>':''
  const label=medal&&p<=3?'':'<span>T'+p+'</span>'
  return '<span class="slot'+(medal?' podium':'')+'" data-position="'+p+'" aria-label="T'+p+'" style="--tone:'+(color(p)||'#d0d7ee')+'">'+icon+label+tie+'</span>'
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
 const attr=favorite.attr?'<img class="sigil" src="assets/attr-'+esc(favorite.attr)+'.png" alt="">':''
 return '<span class="face"><img src="'+esc(favorite.art)+'" class="art" alt="">'+rim+attr+growth('m',favorite.level,favorite.rank)+'</span>'
}
function panorama(b){
 const near=page.mode==='near', list=page.mode==='list'
 const repeated=list&&page.positions.length>=40
 const label=near?'与 T'+page.selection+' 差':'与上一位差'
 const context=b.song?(b.song.cover?'<img src="'+esc(b.song.cover)+'" alt="">':'')+esc(b.song.title):'总榜'
 function measure(title,value){
   return value==null?'':'<span class="cell'+(Math.abs(value)>=1000000?' large':'')+'" data-period="'+title+'"><span>'+title+'</span>'+delta(value)+'</span>'
 }
 const rows=b.rows.map((r,i)=>{
   const p=r.position,d=r
   const chosen=near&&p===page.selection
   const changes=near||list?measure(label,r.gap):measure('近 1 小时',r.hour)+measure('近 24 小时',r.day)
   const gains=changes?'<div class="bump">'+changes+'</div>':''
   const val=r.abnormal?'<small>异常</small> '+fmt(r.score):r.score==null&&chosen?'<small>未获取</small>':fmt(r.score)
   const photo=portrait(r.favorite)
   const pid=d.profileId?'<span class="pid'+(d.profileId.length>13?' long':'')+'">ID '+esc(d.profileId)+'</span>':''
   const traits=(d.playerLevel!=null?'<span>等级 '+d.playerLevel+'</span>':'')+(d.totalPower!=null?'<span>综合力 '+fmt(d.totalPower)+'</span>':'')
   const reprise=repeated&&i&&i%20===0?'<div class="repeat"><span class="context">'+context+'</span></div>':''
   return reprise+'<div class="entry'+(chosen?' target':'')+'" data-p="'+p+'" style="--tone:'+(color(p)||'#c7d3ea')+'">'+place(p,r,true)+
      '<div class="record">'+photo+
      '<span class="name" dir="auto">'+esc(r.name??'未获取')+'</span><span class="score"'+(r.score>=10000000?' data-long':'')+'>'+val+'</span>'+pid+
      (traits?'<span class="traits">'+traits+'</span>':'')+gains+'</div>'+lineup(d.cards)+'</div>'
 }).join('')
 return '<div class="overviewRoster">'+rows+'</div>'
}
function plot(data){
  const whole=data.whole, end=data.end, start=data.start
  const traces=data.lines.map(line=>{
    const points=line.points.map(([t,v,gap])=>({t,v,gap}))
    return {p:line.position,points,last:points.at(-1)}
  }).filter(group=>group.last)
  if(start==null||end==null||!traces.length)return '<div class="plot"><h3>'+(whole?'本期全程':'近 24 小时')+'<span>万分</span><span class="upto">暂无历史</span></h3></div>'
  const all=traces.flatMap(group=>group.points.filter(pt=>pt.v!=null).map(pt=>pt.v))
  const empty=traces.every(group=>group.points.filter(pt=>pt.v!=null).length<2)
  const low=Math.min(...all),high=Math.max(...all)
  const size=Math.max(1,Math.ceil((high-low)/4/10000))
  let step=[1,2,3,4,5,6,8,10,12,15,20,25,30,40,50,100,200,500,1000].find(m=>m>=size&&Math.floor(low/(m*10000))*m*10000+m*40000>=high)||Math.max(size*2,1)
  if(!all.length)step=1
  const min=all.length?Math.floor(low/(step*10000))*step:0
  const left=Math.max(116,24+23*String(min+step*4).length),right=949,top=50,bottom=546
  const X=t=>left+(t-start)/Math.max(1,end-start)*(right-left)
  const Y=v=>bottom-(v/10000-min)/(step*4)*(bottom-top)
  let svg='<rect x="'+left+'" y="'+top+'" width="'+(right-left)+'" height="'+(bottom-top)+'" fill="#384474" opacity=".07"/>'
  const label=(x,y,str,anchor='middle',cls='')=>`<text x="${x}" y="${y}" text-anchor="${anchor}" class="${cls}">${str}</text>`
  for(let k=0;k<=4;k++){
    const raw=start+(end-start)*k/4
    const stamp=k>0&&k<4&&end-start>day?Math.round(raw/hour)*hour:raw
    const x=X(stamp),y=bottom-k*(bottom-top)/4
    svg+=`<path class="grid" d="M${left} ${y}H${right}"/><path class="guide" d="M${x} ${top}V${bottom}"/>`
    if(all.length)svg+=label(left-18,y+12.5,min+k*step,'end')
    if(start===end&&k)continue
    svg+=label(x,bottom+60,time(stamp,'clock'),'middle','clock')
    if(whole&&end-start>day||k===0||k===4)svg+=label(x,bottom+111,time(stamp,'date'),'middle','date')
  }
  const order=[...traces].sort((a,b)=>b.last.v-a.last.v)
  const gap=Math.min(63,(bottom-top)/Math.max(1,order.length-1))
  const groups=[]
  for(const [i,t] of order.entries()){
    groups.push({sum:Y(t.last.v)-gap*i,n:1})
    while(groups.length>1){
      const a=groups.at(-2),b=groups.at(-1)
      if(a.sum/a.n<=b.sum/b.n)break
      a.sum+=b.sum
      a.n+=b.n
      groups.pop()
    }
  }
  let k=0
  for(const g of groups){
    const base=Math.max(top,Math.min(bottom-gap*(order.length-1),g.sum/g.n))
    for(let i=0;i<g.n;i++,k++)order[k].tag=base+k*gap
  }
  const marksByTime=new Map()
  const crowded=order.some((t,i)=>i&&t.last.t===order[i-1].last.t&&Math.abs(Y(t.last.v)-Y(order[i-1].last.v))<5)
  let leaders=''
  for(const {p,points,last,tag} of traces){
    const segments=[]
    let active=null
    for(const pt of points){
      if(pt.gap||pt.v==null)active=null
      if(pt.v==null)continue
      if(!active){active=[];segments.push(active)}
      active.push(pt)
    }
    svg+=`<g data-line="${p}" style="--tone:${color(p)}">`
    for(const segment of segments){
      if(segment.length>1)svg+=`<path class="trace" d="M${segment.map(pt=>X(pt.t)+' '+Y(pt.v)).join('L')}"/>`
      for(const pt of new Set([segment[0],segment.at(-1)])){
        const x=X(pt.t),y=Y(pt.v),r=pt===last?8:6
        svg+=`<circle cx="${x}" cy="${y}" r="${r}"/>`
        if(!marksByTime.has(pt.t))marksByTime.set(pt.t,[])
        marksByTime.get(pt.t).push({p,x,y,r})
      }
    }
    const leader=`<path class="lead" data-for="${p}" style="--tone:${color(p)}" d="M${X(last.t)+6} ${Y(last.v)}C${right+24} ${Y(last.v)} ${right+31} ${tag} ${right+60} ${tag}h5"/>`
    if(crowded)leaders+=leader
    else svg+=leader
    svg+=label(right+77,tag+14,'T'+p,'start','tag')+'</g>'
  }
  for(const marks of marksByTime.values()){
    marks.sort((a,b)=>a.y-b.y)
    for(let i=marks.length-2;i>=0;i--){
      const {p,x,y,r}=marks[i],next=marks[i+1]
      if(next.y-y>=5)continue
      const cut=(y+next.y)/2
      svg+=`<circle cx="${x}" cy="${y}" r="${r-1}" style="--tone:${color(p)};stroke:none;clip-path:inset(0 0 ${694-cut}px 0) view-box"/>`
    }
  }
  svg+=leaders

  return `<div class="plot"><h3>${whole?'本期全程':'近 24 小时'}<span>万分</span>${empty?'<span class="upto">每档至多 1 点</span>':''}</h3><svg viewBox="0 0 1140 694">${svg}</svg></div>`
}
function board(b){
  return '<section>'+boardTitle(b)+panorama(b)+b.plots.map(plot).join('')+'</section>'
}

const main=document.querySelector('main')
if(page.mode==='watch'){
  window.takiReady=renderWatch(main)
}else{
main.className=page.mode+(page.positions.length===1?' one':'')+' broad'
if(page.mode==='list'&&page.positions.length>=40)main.classList.add('dense')
main.innerHTML=header()+page.boards.map(board).join('')
for(const text of page.notes){
  const note=document.createElement('p')
  note.className='notice'
  note.textContent=text
  main.append(note)
}
window.takiReady=(async()=>{
  await document.fonts.ready
  const nodes=[...main.querySelectorAll('.record .score')]
  const factors=nodes.map(n=>Math.min(1,(n.parentElement.getBoundingClientRect().right-parseFloat(getComputedStyle(n.parentElement).paddingRight)-n.parentElement.querySelector('.name').getBoundingClientRect().right-8)/n.getBoundingClientRect().width))
  for(const [i,n] of nodes.entries())if(factors[i]<1)n.style.transform='scaleX('+Math.max(.1,factors[i])+')'
})()
}
