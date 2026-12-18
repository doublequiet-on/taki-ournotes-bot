'use strict';
const palette=['#ffd681','#ff91b5','#bdadff','#80caff','#76e3d2','#ffab83','#dda5e9','#b4c5ff','#d2e9a1','#eceafa']
const hour=3600000, day=24*hour
const fmt=n=>n==null?'':n.toLocaleString('en-US')
function safe(v){
  return String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
}
function clock(t,zone,format='stamp'){
  const iso=new Date(t+zone*hour).toISOString()
  const date=iso.slice(5,10).replace('-','/')
  const time=iso.slice(11,iso.slice(17,19)==='00'?16:19)
  if(format==='date') return date
  if(format==='time') return time
  return date+' '+time
}

function delta(n){
  if(n==null)return ''
  return '<span class="'+(n>0?'up':n<0?'down':'flat')+'">'+(n>0?'+':n<0?'−':'')+fmt(Math.abs(n))+'</span>'
}
function head(d,title){
  const stamp=t=>clock(t,d.zone)
  const zone='UTC'+(d.zone?'+'+d.zone:'')
  const logo='<div class="logo">'+(d.logo?'<img src="'+safe(d.logo)+'" alt="'+safe(d.band)+'">':safe(d.band))+'</div>'
  let timing=d.season.end==null?'':'<span><i>赛季截止</i>'+stamp(d.season.end)+'</span>'
  if(d.view==='race'){
    if(d.instant||d.to==null)timing='<span>暂无历史</span>'
    else if(d.from==null)timing='<span><i>起点缺测</i>末次观测 '+stamp(d.to)+'</span>'
    else timing='<span><i>'+(d.rows.some(r=>r.show)?'竞速时段':'已有观测')+'</i>'+stamp(d.from)+' 至 '+stamp(d.to)+'</span>'
  }else if(['marks','single','lines'].includes(d.view)){
    const times=d.rows.map(r=>r.observed).filter(Number.isFinite)
    if(times.length){
      const first=Math.min(...times),last=Math.max(...times)
      timing+='<span><i>末次观测</i>'+stamp(first)+(last===first?'':' – '+clock(last,d.zone,clock(first,d.zone,'date')===clock(last,d.zone,'date')?'time':'stamp'))+'</span>'
    }
  }
  return '<header>'+logo+'<h1>'+title+'</h1><div class="scope">'+safe(d.region)+'　第 '+d.season.id+' 赛季<b>'+zone+'</b></div></header>'+
    '<div class="timing">'+timing+'</div>'
}
// This public identifier is independent of the private race matching key.
function profileFields({profileId,playerLevel,totalPower}){
 const fields=[]
 if(typeof profileId==='string'&&/^[1-9]\d{0,18}$/.test(profileId))
    fields.push('<span class="player-id"><i>ID</i>'+profileId+'</span>')
 if(Number.isSafeInteger(playerLevel)&&playerLevel>0)
    fields.push('<span class="level"><i>等级</i>'+playerLevel+'</span>')
 if(Number.isSafeInteger(totalPower)&&totalPower>0)
    fields.push('<span class="power"><i>综合力</i>'+fmt(totalPower)+'</span>')
 return fields.length?'<div class="profile">'+fields.join('')+'</div>':''
}
function table(labels,widths,rows,classes,left,extra=''){
  const align=i=>left.includes(i)?' left':''
  const content=(value,i)=>['nick','score','pos'].includes(classes[i])?value:'<span class="num">'+value+'</span>'
  return '<section class="'+(classes.includes('gain')?'sprint':'ranking')+extra+'"><table><colgroup>'+widths.map(w=>'<col style="width:'+w+'px">').join('')+'</colgroup><thead><tr>'+
    labels.map((label,i)=>'<th class="'+align(i)+'">'+label+'</th>').join('')+'</tr></thead><tbody>'+
    rows.map(({cells,color,current,profile})=>'<tr class="'+(current?'current':'')+'" style="--line:'+color+'">'+cells.map((cell,i)=>'<td class="'+classes[i]+align(i)+(cell==='未知'?' unknown':'')+'">'+content(cell,i)+'</td>').join('')+(profile?'<td class="metadata" colspan="'+(cells.length-1)+'">'+profile+'</td>':'')+'</tr>').join('')+
    '</tbody></table></section>'
}
const fixedColors=new Map([1,2,3,10,50,100,200,500,1000].map((position,i)=>[position,palette[i]]))
function coloredRanks(rows){
  const colors=new Map()
  for(const r of rows) if(fixedColors.has(r.position)) colors.set(r.position,fixedColors.get(r.position))
  const occupied=new Set(colors.values())
  for(const [i,p] of [3000,5000,7500,10000].entries()){
    if(rows.some(r=>r.position===p)&&!occupied.has(palette[i])){
      colors.set(p,palette[i])
      occupied.add(palette[i])
    }
  }
  const free=palette.filter(c=>!occupied.has(c))
  for(const p of rows.map(r=>r.position).sort((a,b)=>a-b)) if(!colors.has(p))colors.set(p,free.shift())
  return rows.map(r=>({...r,color:colors.get(r.position)}))
}
function rankSymbol(rank) {
  const img=[null,'ImageRanking1st','ImageRanking2ng','ImageRanking3rd'][rank]
  return img?'<img class="medal" alt="第 '+rank+' 名" src="assets/'+img+'.png">':rank==null?'':'第 '+fmt(rank)+' 名'
}
function playerFace(r){
  if(!r.avatar)return ''
  const frame=r.rarity?'<img class="rim" alt="" src="assets/frame-'+safe(r.rarity)+'.png">':''
  const attr=r.attr?'<img class="sigil" alt="" src="'+safe(r.attr)+'">':''
  return '<span class="face"><img class="portrait" alt="" src="'+safe(r.avatar)+'">'+frame+attr+'</span>'
}
function playerCard(r){
  return r.folio?'<img class="folio" src="'+safe(r.folio)+'" alt="玩家名片">':''
}
function tierLabel(position,medal){
 const redundant=medal&&Number.isInteger(position)&&position>0&&position<=3
 return '<span class="tier"'+(redundant?' hidden':'')+'>T'+safe(position)+'</span>'
}
function rankPlace(r,cap){
 const podium=Number.isInteger(r.rank)&&r.rank>=1&&r.rank<=3, tag='T'+safe(r.position)
 const icon=podium?rankSymbol(r.rank):''
 const label=tierLabel(r.position,icon)
 return '<div class="place'+(podium?' podium':'')+'" role="img" aria-label="'+tag+(podium?' 第 '+r.rank+' 名':'')+'">'+icon+label+cap+'</div>'
}
function markTable(d){
  const times=d.rows.map(r=>r.observed).filter(Number.isFinite)
  const mixed=new Set(times).size>1
  const crossDay=new Set(times.map(t=>clock(t,d.zone,'date'))).size>1
  const rows=d.rows.map(r=>{
    const ap=r.point
    const change=duration=>delta(duration===hour?r.hour:r.day)
    const face=playerFace(r)
    const folio=playerCard(r)
    const who='<div class="who"><span class="handle" dir="auto">'+safe(r.name||(ap==null?'':'未获取'))+'</span>'+folio+'</div>'
    const when=mixed&&Number.isFinite(r.observed)?'<time>'+(crossDay?clock(r.observed,d.zone,'date')+'<br>':'')+clock(r.observed,d.zone,'time')+'</time>':''
    return '<div class="entrant'+(ap==null?' nodata':'')+'" style="--line:'+r.color+'">'+rankPlace(r,when)+'<div class="person">'+face+who+'</div><div class="total">'+(ap==null?'<small>未获取</small>':fmt(ap))+'</div>'+
       '<div class="h1d">'+change(hour)+'</div><div class="h24d">'+change(day)+'</div>'+profileFields(r)+'</div>'
  })
  return '<section class="tour'+(d.rows.some(r=>r.position>=10000)?' wide':'')+'"><div class="rail"><span>档位</span><span>玩家</span><span>当前 AP</span><span>近 1 小时</span><span>近 24 小时</span></div>'+rows.join('')+'</section>'
}
function splitTag(name,width){
  // Reserve a slot for each grapheme and keep complete Unicode sequences together.
  const ctx=document.createElement('canvas').getContext('2d')
  ctx.font='620 16.5px Roboto,Noto,sans-serif'
  const lines=[]
  let part=''
  for(const {segment} of new Intl.Segmenter('zh',{granularity:'grapheme'}).segment(String(name))){
    if(part&&ctx.measureText(part+segment).width>width-5){lines.push(part);part=''}
    part+=segment
  }
  return [...lines,part]
}
function tagText(parts,x){
  return parts.map((s,i)=>'<tspan x="'+x+'" dy="'+(i?21:-(parts.length-1)*10.5)+'">'+safe(s)+'</tspan>').join('')
}
function placeTags(tags,top,bottom,gap){
  if(!tags.length)return
  tags.sort((a,b)=>a.y-b.y)
  let total=0
  const blocks=[]
  for(const tag of tags){
    const extra=((tag.parts?.length??1)-1)*21
    tag.offset=total+extra/2
    total+=gap+extra
    blocks.push({sum:tag.y-tag.offset,n:1})
    while(blocks.length>1){
      const a=blocks.at(-2),b=blocks.at(-1)
      if(a.sum/a.n<=b.sum/b.n)break
      a.sum+=b.sum
      a.n+=b.n
      blocks.pop()
    }
  }
  let i=0
  for(const b of blocks){
    const base=Math.max(top,Math.min(bottom-total+gap,b.sum/b.n))
    for(let j=0;j<b.n;j++,i++)tags[i].ty=base+tags[i].offset
  }
}
function timeTicks(from,to,zone){
  const span=to-from
  if(span<=0)return [from]
  // Keep the two real endpoints and put interior ticks on local clock boundaries.
  const step=[1,2,5,10,15,30,60,120,300,600,900,1800,3600,7200,10800,14400,21600]
    .map(s=>s*1000).find(s=>s>=span/4)||Math.ceil(span/4/hour)*hour
  const offset=zone*hour, margin=span/4.7
  const axis=[from]
  for(let t=Math.ceil((from+offset+margin)/step)*step-offset;t<=to-margin;t+=step)axis.push(t)
  return [...axis,to]
}
function chart(title,series,{from,to,label,height=314,tagWidth=59,ticks=4,anchor=false,axis=null,caption="",hideTag=false,historyInHeader=false,dateEnds=null}){
  const spotlight=series.some(s=>s.strong)
  const players=title.includes('个人')
  if(players){
    if(series.some(s=>splitTag(s.name,tagWidth).length>1))tagWidth=127
    series=series.map(s=>({...s,parts:splitTag(s.name,tagWidth)}))
    height=Math.max(height,series.reduce((h,s)=>h+25+(s.parts.length-1)*21,80))
  }
  const left=61, right=476-tagWidth-(hideTag?18:32), top=20,bottom=height-(dateEnds?59:42)
  const lines=series.map(s=>({...s,points:s.points.filter(([t])=>t>=from&&t<=to)}))
  // A full season can exceed the browser's argument limit for Math.min(...values).
  let min=Infinity,max=-Infinity,noHistory=true
  for(const s of lines){
    let count=0
    for(const [,v] of s.points)if(v!=null){
      min=Math.min(min,v)
      max=Math.max(max,v)
      if(++count>1)noHistory=false
    }
  }
  if(min===Infinity)return '<section class="chart"><h2>'+title.replace('　AP','')+(players?'':'<span class="unit">AP</span>')+'<em>暂无历史</em></h2></section>'
  const step=[5,10,20,25,50,100,200,250,500,1000,1500,2000,2500,5000,10000].find(step=>step*5>=max-min)||Math.max(20000,Math.ceil((max-min)/50000)*10000)
  const low=min===max?Math.max(0,min-step*2):Math.floor(min/step)*step
  const high=min===max?max+step*2:Math.ceil(max/step)*step
  const X=t=>to===from?right:left+(t-from)/(to-from)*(right-left)
  const Y=v=>bottom-(v-low)/(high-low)*(bottom-top)
  let svg='<defs><linearGradient id="shade'+height+from+'" x1="0" x2="0" y1="0" y2="1"><stop stop-color="'+series[0].color+'" stop-opacity=".18"/><stop offset="1" stop-color="'+series[0].color+'" stop-opacity=".01"/></linearGradient></defs>'
  svg+='<rect x="'+left+'" y="'+top+'" width="'+(right-left)+'" height="'+(bottom-top)+'" fill="#384474" opacity=".065"/>'
  for(let ap=low;ap<=high;ap+=step){
    svg+='<path class="grid" d="M'+left+' '+Y(ap)+'H'+right+'"/><text text-anchor="end" x="'+(left-7)+'" y="'+(Y(ap)+5)+'">'+fmt(ap)+'</text>'
  }
  const ticksAt=axis||Array.from({length:ticks+1},(_,i)=>from+(to-from)*i/ticks)
  for(const t of new Set(ticksAt)){
    const x=X(t)
    svg+='<path class="tick" d="M'+x+' '+top+'V'+bottom+'"/><text text-anchor="middle" x="'+x+'" y="'+(bottom+25)+'">'+safe(label(t))+'</text>'
    if(dateEnds && (t===ticksAt[0]||t===ticksAt.at(-1)))svg+='<text class="day-stamp" text-anchor="middle" x="'+x+'" y="'+(bottom+46)+'">'+safe(dateEnds(t))+'</text>'
  }
  const tags=[]
  let highlighted=''
  for(const [order,s] of lines.entries()){
    let pen=false,path='',tail,markers='',segmentStart,segmentX
    const color=s.color
    s.points.forEach(([t,v,broken],i)=>{
      if(broken)pen=false
      if(v==null){pen=false;return}
      const x=X(t),y=Y(v)
      if(!pen){segmentStart=path.length;segmentX=x}
      path+=(pen?'L':'M')+x+' '+y
      const prev=s.points[i-1],next=s.points[i+1]
      const endpoint=!pen||next?.[1]==null||next[2]
      const spacing=Math.min(prev?x-X(prev[0]):Infinity,next?X(next[0])-x:Infinity)
      if(endpoint||spacing>=12){
        // Hourly archives can have hundreds of short, disjoint segments.
        // Keep every endpoint visible without covering its neighbours with outlines.
        const dense=spacing<7
        const radius=dense?1.5:endpoint?(s.strong?4:3.3):2.5
        markers+='<circle cx="'+x+'" cy="'+y+'" r="'+radius+'" fill="'+color+'" stroke="#202746" stroke-width="'+(dense?0:1.2)+'"/>'
      }
      if(hideTag&&endpoint&&x-segmentX>=6){
        svg+='<path d="'+path.slice(segmentStart)+'V'+bottom+'H'+segmentX+'Z" fill="url(#shade'+height+from+')"/>'
      }
      pen=true
      tail={...s,x,y}
    })
    if(tail&&!hideTag) tags.push(tail)
    const outline=s.strong?'<path d="'+path+'" stroke="#131b34" stroke-width="6.4" stroke-linejoin="round" stroke-linecap="round" fill="none"/>':''
    const trace='<g opacity="'+(spotlight&&!s.strong?'.55':'1')+'">'+outline+'<path class="trace" data-order="'+order+'" d="'+path+'" stroke="'+color+'" fill="none" stroke-width="'+(s.strong?3.9:hideTag?2.85:2.15)+'" stroke-linejoin="round" stroke-linecap="round"/>'+markers+'</g>'
    if(s.strong)highlighted=trace
    else svg+=trace
  }
  svg+=highlighted
  placeTags(tags,top,bottom,lines.length>5?25:29)
  for(const s of tags){
    const edge=anchor?Math.min(s.x,right):right
    if(anchor&&s.x<right-10){
      const above=Math.max(top,s.y-36)
      if(tags.every(tag=>tag===s||Math.abs(tag.x-s.x)>75||Math.abs(tag.ty-above)>=24))s.ty=above
    }
    const dash=s.x<edge-3?' stroke-dasharray="3 4"':''
    svg+='<path'+dash+' d="M'+s.x+' '+s.y+'C'+(edge+9)+' '+s.y+' '+(edge+10)+' '+s.ty+' '+(edge+23)+' '+s.ty+'h3'+'" stroke="'+s.color+'" opacity="'+(spotlight&&!s.strong?'.55':'1')+'" stroke-width="'+(s.strong?2:1.25)+'" fill="none"/>'+
      '<text class="tag" x="'+(edge+31)+'" y="'+(s.ty+5.8)+'" style="--line:'+s.color+';'+(s.strong?'font-weight:620;':spotlight?'opacity:.86;':'')+(anchor?'paint-order:stroke;stroke:#23294a;stroke-width:4px':'')+'">'+(s.parts?tagText(s.parts,edge+31):safe(s.name))+'</text>'
  }
  return '<section class="chart"><h2>'+title.replace('　AP','')+(title.includes(' AP ')?'':'<span class="unit">AP</span>')+'<em>'+(noHistory&&!historyInHeader?'暂无历史':caption)+'</em></h2><svg viewBox="0 0 476 '+height+'">'+svg+'</svg></section>'
}

function hero(d){
 const r=d.rows[0],ap=r.point
 const change=(duration,name)=>{
    const n=duration===hour?r.hour:r.day
    return n==null?'':'<div><i>'+name+'</i>'+delta(n)+'</div>'
 }
 const award=Number.isInteger(r.rank)&&r.rank>0&&r.rank<=3?rankSymbol(r.rank):''
 const other=!award&&r.rank!=null&&r.rank!==r.position?'<span class="actual">'+rankSymbol(r.rank)+'</span>':''
 const info='<div class="topper" style="--line:'+r.color+'"><div class="anchor" role="img" aria-label="T'+safe(r.position)+(r.rank?' 第 '+safe(r.rank)+' 名':'')+'">'+award+tierLabel(r.position,award)+other+'</div>'+
   '<div class="person">'+playerFace(r)+'<div class="who"><span class="handle" dir="auto">'+safe(r.name||'未获取')+'</span>'+playerCard(r)+'</div></div>'+
   '<div class="point">'+(ap==null?'<small>未获取</small>':fmt(ap)+'<i>AP</i>')+'</div></div>'
 return '<section class="solo">'+info+profileFields(r)+'<div class="changes">'+change(hour,'近 1 小时')+change(day,'近 24 小时')+'</div></section>'
}
function trends(d){
  const one=d.view==='single'
  const colors=new Map(d.rows.map(r=>['T'+r.position,r.color]))
  const time=t=>clock(t,d.zone,'time')
  return d.plots.map(plot=>{
    const lines=plot.lines.map(s=>({...s,color:colors.get(s.name)||'#d0d7ee'}))
    const to=plot.end, from=plot.start
    const opts={hideTag:one,tagWidth:one?22:lines.some(l=>l.name.length>=6)?79:66,height:one?274:lines.length>5?407:342}
    const count=one?lines[0].points.length+' 个观测点':''
    if(plot.day){
      const lone=one&&lines[0]?.points.length===1&&d.plots.length===1
      const span=to-from
      const duration=[span>=hour?Math.floor(span/hour)+' 小时':'',span%hour>=60000?Math.floor(span%hour/60000)+' 分':''].filter(Boolean).join(' ')
      const caption=[count,span>0&&span<day?'跨度 '+(duration||'不足 1 分钟'):''].filter(Boolean).join(' · ')
      return chart('近 24 小时',lines,{...opts,from,to,axis:timeTicks(from,to,d.zone),label:time,dateEnds:t=>clock(t,d.zone,'date'),height:lone?228:opts.height,caption})
    }
    if(to-from<=2*day)return chart('本赛季　AP',lines,{...opts,from,to,caption:count,axis:timeTicks(from,to,d.zone),label:time,dateEnds:t=>clock(t,d.zone,'date')})
    const step=Math.ceil((to-from)/day/4)*day
    const axis=[from]
    if(from!=null&&to!=null&&step>0)for(let t=from+step;t<to-.6*step;t+=step)axis.push(t)
    axis.push(to)
    return chart('本赛季　AP',lines,{...opts,from,to,caption:count,label:t=>clock(t,d.zone,'date'),axis})
  }).join('')
}
function history(d){
 const now=d.seasons[0]
 if(!now)return '<section class="chart"><h2>同期对比<em>暂无历史</em></h2></section>'
 const elapsed=now.sync==null?null:now.sync-now.start
 const stamp=t=>clock(t,d.zone)
 const elapsedText=elapsed==null?'':['开季',Math.floor(elapsed/day)+' 天',Math.floor(elapsed%day/hour)+' 小时',elapsed%hour>=60000?Math.floor(elapsed%hour/60000)+' 分':''].filter(Boolean).join(' ')
 const intro='<h2>T'+safe(d.rows[0].position)+'　同期对比<em>'+elapsedText+'</em></h2>'
 const list=d.seasons.map((s,i)=>'<div class="edition" style="--line:'+palette[i%palette.length]+'"><div class="edition-name">第 '+safe(s.id)+' 季</div>'+
    '<div class="window"><span>'+stamp(s.start)+'</span><span>'+stamp(s.end)+'</span></div>'+
    '<div class="synced">'+(fmt(s.same)||'<small>缺测</small>')+'</div>'+
    '<div class="vs">'+(i?delta(s.gap):'')+'</div>'+
    '<div class="observed">'+(i?fmt(s.last):'')+'</div></div>').join('')
 const top='<div class="columns"><span>赛季</span><span>起止时间</span><span>同期 AP</span><span>较本季</span><span>末次 AP</span></div>'
 const lines=(d.plots[0]?.lines||[]).map((s,i)=>({...s,name:'第 '+d.seasons[i].id+' 季',color:palette[i%palette.length]}))
 const days=Math.ceil(Math.max(...d.seasons.map(s=>s.end-s.start))/day)
 return '<section class="compare">'+intro+top+list+'</section>'+chart('开季后走势　AP',lines,{from:0,to:days*day,label:t=>+(t/day).toFixed(2)+' 天',anchor:true,tagWidth:69})
}
function draw(d){
  const header=head(d,d.view==='race'?'前十竞速':'激奏榜线')
  if(d.view==='history')return header+history(d)
  if(d.view==='board'||d.view==='near')return header+board(d)
  if(d.view==='race')return header+race(d)
  const ranks={...d,rows:coloredRanks(d.rows)}
  return header+(d.view==='single'?hero(ranks):markTable(ranks))+trends(ranks)
}
function board(d){
  const target=d.rows.find(r=>r.position===d.target)
  const near=d.view==='near'
  const screen=d.rows.map((r,i)=>{
    const gap=r.gap
    const tied=r.rank!=null&&r.rank!==r.position&&r.rank>3
    const detail=tied?'<span class="tie">并列 '+fmt(r.rank)+'</span>':''
    const face=playerFace(r)
    const who='<div class="person">'+face+'<div class="who"><span class="handle" dir="auto">'+safe(r.name||'未获取')+'</span></div></div>'
    return {profile:profileFields(r),current:near&&r.position===d.target,color:'#cedaf3',cells:[rankPlace(r,detail),who,fmt(r.point)||'<small>未获取</small>',delta(gap)]}
  })
  if(near&&target?.point==null){
    for(const row of screen)row.cells.pop()
    return table(['位置','玩家','当前 AP'],[75,276,125],screen,['pos','nick','score'],[0,1],' no-gap')
  }
  const gapTitle=near?'与 T'+safe(d.target)+' 差':'与上一位差'
  const block=(part,repeat)=>table(['位置',repeat?'玩家 <span class="bandName">'+safe(d.band)+'</span>':'玩家','当前 AP',gapTitle],[75,192,96,113],part,['pos','nick','score','gap'],[0,1],repeat?' repeat':'')
  if(near||screen.length<40)return block(screen,false)
  let html=''
  for(let i=0;i<screen.length;i+=20)html+=block(screen.slice(i,i+20),i>0)
  return html
}
function instantRace(lines,caption){
  const center=252, left=62, right=466
  const focus=lines.some(l=>l.strong)
  lines=lines.map((l,i)=>({...l,side:i%2===0?1:-1,parts:splitTag(l.name,133)}))
  const values=lines.map(r=>r.points.at(-1)?.[1]).filter(v=>v!=null)
  if(!values.length)return ''
  const step=[5,10,20,25,50,100,200,250,500,1000,1500,2000,2500,5000,10000].find(n=>n*6>=Math.max(...values)-Math.min(...values))||Math.max(20000,Math.ceil((Math.max(...values)-Math.min(...values))/50000)*10000)
  const low=Math.floor(Math.min(...values)/step)*step,high=Math.max(low+step,Math.ceil(Math.max(...values)/step)*step)
  const depth=side=>lines.filter(t=>t.side===side).reduce((h,t)=>h+27+(t.parts.length-1)*21,25)
  const top=26,bottom=Math.max(266,depth(-1),depth(1)),Y=v=>bottom-(v-low)/(high-low)*(bottom-top)
  let svg='<path class="tick" d="M'+center+' '+(top-9)+'V'+(bottom+9)+'" />'
  for(let ap=low;ap<=high;ap+=step)svg+='<path class="grid" d="M'+left+' '+Y(ap)+'H'+right+'"/><text text-anchor="end" x="'+(left-7)+'" y="'+(Y(ap)+5)+'">'+fmt(ap)+'</text>'
  const tags=[]
  for(const [i,s] of lines.entries()){
   const ap=s.points.at(-1)?.[1]
   if(ap==null)continue
   const y=Y(ap),side=s.side
   tags.push({...s,y,side})
   svg+='<g opacity="'+(focus&&!s.strong?'.55':'1')+'"><path class="trace" data-order="'+i+'" d="M'+center+' '+y+'" stroke="'+s.color+'" fill="none"/><circle cx="'+center+'" cy="'+y+'" r="3.4" fill="'+s.color+'" stroke="#202746" stroke-width="1"/></g>'
  }
  for(const side of [-1,1]){
   const items=tags.filter(t=>t.side===side)
   placeTags(items,top,bottom,27)
   for(const t of items){
    const textX=center+side*45,anch=side===1?'start':'end'
    svg+='<path d="M'+center+' '+t.y+'C'+(center+side*17)+' '+t.y+' '+(center+side*14)+' '+t.ty+' '+(center+side*38)+' '+t.ty+'" stroke="'+t.color+'" stroke-width="'+(t.strong?2:1.5)+'" opacity="'+(focus&&!t.strong?'.55':'1')+'" fill="none"/>'
    svg+='<text class="tag" text-anchor="'+anch+'" x="'+textX+'" y="'+(t.ty+5.8)+'" style="--line:'+t.color+';'+(t.strong?'font-weight:620;':focus?'opacity:.86;':'')+'paint-order:stroke;stroke:#1c1a32;stroke-width:4px">'+tagText(t.parts,textX)+'</text>'
   }
  }
  return '<section class="chart"><h2>个人 AP 分布<em>'+caption+'</em></h2><svg viewBox="0 0 476 '+(bottom+14)+'">'+svg+'</svg></section>'
}
function race(d){
  const single=d.instant
  const people=d.rows.filter(r=>r.show)
  const rows=people.map((r,i)=>{
    const flag=r.new?'<b>新进前十</b>':''
    const color=r.position===d.target?'#92fbfa':palette[i]
    const who='<div class="person">'+playerFace(r)+'<div class="who"><span class="handle" dir="auto">'+safe(r.name||'未获取')+'</span>'+flag+'</div></div>'
    const tie=r.rank!==r.position&&r.rank>3?'<span class="tie">并列 '+fmt(r.rank)+'</span>':''
    return {profile:profileFields(r),color,current:r.position===d.target,cells:[rankPlace(r,tie),who,fmt(r.start)||(single?'':'<small>缺起点</small>'),fmt(r.point)||'<small>未获取</small>',delta(r.net),r.gainRank??'',delta(r.gap)]}
  })
  const labels=['档位','玩家','起始 AP','结束 AP','净增 AP','净增排名',d.target?'与 T'+d.target+' 差':'与上一位差']
  const top=rows.length?table(labels,[41,89,62,68,69,46,101],rows,['pos','nick','initial','end','amount','gain','gap'],[0,1],single?' snapshot':''):''
  const plot=d.plots[0]
  if(!plot?.lines.length)return top
  const lines=plot.lines.map((line,i)=>{
    const r=d.rows.find(row=>line.name.split(' ')[0]==='T'+row.position)
    const unique=r?.name&&d.rows.filter(t=>t.name===r.name).length===1
    return {...line,name:unique&&!line.strong?r.name:line.name,color:line.strong?'#92fbfa':palette[i]}
  })
  const caption=d.target?'对比 T'+d.target:''
  if(single)return top+instantRace(lines,caption)
  const long=plot.end-plot.start>2*day
  return top+chart('个人 AP 走势',lines,{from:plot.start,to:plot.end,label:t=>clock(t,d.zone,long?'date':'time'),height:454,tagWidth:85,
    dateEnds:long?null:t=>clock(t,d.zone,'date'),axis:timeTicks(plot.start,plot.end,d.zone),caption})
}

window.takiReady=(async()=>{
  await Promise.all([document.fonts.load('620 16.5px Roboto'),document.fonts.load('620 16.5px Noto')])
  const d=window.__TAKI__, main=document.querySelector('main')
  if (d.panel) drawArenaPanel(d, main)
  else main.innerHTML=draw(d)
  for (const text of d.notes || []){
    const note=document.createElement('p')
    note.className='notice'
    note.textContent=text
    main.append(note)
  }
})()
