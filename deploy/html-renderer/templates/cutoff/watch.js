// Shared standings typography, portraits, medals, deck slots and regional clocks come from layout.js.
async function renderWatch(main) {
  const history=page.kind==='history', full=page.kind==='records'
  const kind=history?'历届战绩':full?'变更记录':'个人战绩'
  const img=(url,cls)=>url?'<img alt="" class="'+cls+'" src="'+esc(url)+'">':''
  const rank=n=>n==null?'—':'T'+n
  const number=n=>n>0&&n<=3?place(n,{rank:n},false):rank(n)
  const suffix=page.arena?' AP':''
  const short=t=>t==null?'—':time(t,'tick')
  const fullDate=t=>t==null?'—':time(t,'long').slice(0,-3)
  const label=(text,cls='')=>'<span class="'+cls+'">'+text+'</span>'
  const pageNumber=page.pages?label(esc(page.pages),'w-page'):''
  const zone=esc(page.region+' '+page.timezone)
  const filter=page.filter?label(esc(page.filter),'w-filter'):''
  const category=page.arena?'激奏舞台':'挑战演出'
  const who='<div class="w-who"><strong>'+kind+pageNumber+'</strong>'+label(zone)+filter+'</div>'

  function heading(event){
    const state=!event.start||!event.end?'':page.now<event.start?'尚未开始':page.now>event.end?'已结束':'进行中'
    const dates=[['开始',event.start],['结束',event.end]].filter(d=>d[1]).map(([key,value])=>
      '<div class="w-date">'+(page.arena?'赛季':'活动')+key+'<time>'+fullDate(value)+'</time></div>').join('')
    return '<header class="w-hero">'+img(event.banner,'w-banner')+'<div><h1>'+esc(event.title)+pageNumber+'</h1>'+
      '<div class="w-spec">'+(page.arena?'赛季':category)+' #'+event.id+label(kind,'w-kind')+
      label(zone,'w-zone')+label(state)+filter+'</div>'+dates+'</div></header>'
  }

  function identity(player,sub=''){
    const traits=[player.level?'等级 '+player.level:'',player.power?'综合力 '+fmt(player.power):''].filter(Boolean)
    return '<div class="w-id"><div class="w-account">'+portrait(player.favorite)+
      '<div>'+label(esc(player.name||''),'w-name')+label('ID '+esc(player.id),'w-pid')+'</div></div>'+
      (traits.length?'<div class="w-traits">'+traits.map(t=>label(t)).join('')+'</div>':'')+sub+'</div>'+
      img(player.thumbnail,'w-profile')
  }

  function gains(data){
    const valid=data.map(([,v])=>v).filter(v=>v!=null).map(Number)
    if(!valid.length)return ''
    const high=Math.max(0,...valid),low=Math.min(0,...valid)
    const span=high-low||1,baseline=-low/span*100
    return '<div class="w-bars">'+data.map(([,v])=>{
      const start=baseline+Math.min(Number(v),0)/span*100
      const h=Math.abs(Number(v))/span*100
      return '<i class="'+(v==null?'unknown':sign(v))+'" style="bottom:'+start+'%;height:'+h+'%"></i>'
    }).join('')+'</div>'
  }

  function intro(row){
    const when=row.state?'最后上榜':'观测于'
    const at=row.state?row.visible:row.observed
    const title='<div class="w-key">'+img(row.cover,'w-jacket')+'<div><h2>'+esc(row.title)+'</h2>'+
      (row.music?label('单曲榜  #'+esc(row.music),'w-key-info'):'')+'</div></div>'
    const data=row.gains
    const dates=data.length&&data.some(x=>x[1]!=null)?label('每日'+(page.arena?'变化':'涨分')+' <b>'+
      time(data[0][0],'date')+'–'+time(data.at(-1)[0],'date')+'</b>'):''
    const prior=row.priorStamp&&!row.state?label('名次对比 <b>'+short(row.priorStamp)+'</b>'):''
    const head='<div class="w-head">'+title+(row.player?prior+dates+label(when+' <b>'+short(at)+'</b>'):
      label(esc(row.state)))+'</div>'
    if(!row.player)return head
    const old=row.prior,current=row.rank,move=old&&current?old-current:null
    const change=move===0?label('→','w-was'):move?label((move>0?'↑':'↓')+Math.abs(move),move>0?'plus':'minus'):label(esc(row.marker||''),'plus')
    const position=row.state?(row.state==='榜外'?'榜外':label(esc(row.state),'w-unavailable'))+
      label('末次 '+rank(current),'w-old'):number(current)+change
    const sub=[!row.state&&old?'原 '+rank(old):'',row.best?'最高 '+rank(row.best):''].filter(Boolean)
    const details=sub.length?'<div class="w-prior">'+sub.map(t=>label(t)).join('')+'</div>':''
    const stats='<div class="w-grade"><strong>'+fmt(row.score)+suffix+'</strong>'+gains(data)+'</div>'
    return head+'<div class="w-player"><div class="w-place">'+position+'</div>'+
      identity(row.player,details)+stats+lineup(row.player.cards)+'</div>'
  }

  function swaps(record){
    if(record.initial.length)return '<div class="w-first">'+lineup(record.initial)+'</div>'
    if(record.changes==null)return label('未知','w-none')
    if(!record.changes.length)return label('—','w-none')
    const width=record.changes.length===4?' four':''
    return '<div class="w-swaps'+width+'">'+record.changes.map(c=>{
      const slots=['member','support'].filter(k=>c[k]).map(k=>{
        const type=k==='member'?'m':'s'
        return '<div class="w-pair">'+stampCard(c.before[k],type)+'→'+stampCard(c.after[k],type)+'</div>'
      }).join('')
      return '<div class="w-slot">'+c.slot+' 号位'+slots+'</div>'
    }).join('')+'</div>'
  }

  function table(rows){
    const wide=full&&rows.some(r=>r.changes==null||r.changes.length||r.initial.length)
    const fields=['观测时间',page.arena?'AP 变化':'涨分',page.arena?'AP':'成绩','名次变化']
    if(wide)fields.push('卡位变化')
    const headers='<div class="w-line w-columns">'+fields.map(t=>label(t)).join('')+'</div>'
    return '<div class="w-table'+(wide?' w-changes':'')+'">'+headers+rows.map(r=>{
      const before=r.crossed?'榜外':r.previous&&r.previous!==r.rank?rank(r.previous):''
      const past=before?label(before+' → ','w-was'):''
      const color=before?(r.crossed||r.previous>r.rank?'plus':'minus'):''
      const gain=r.first?label('首次观测','w-was'):r.delta==null?'—':delta(r.delta)
      return '<div class="w-line"><time>'+short(r.stamp)+'</time>'+gain+label(fmt(r.score),'w-after')+
        '<div>'+past+label(rank(r.rank),color)+'</div>'+(wide?swaps(r):'')+'</div>'
    }).join('')+'</div>'
  }

  function graph(row,wide){
    const points=row.points, visible=points.filter(p=>p[1]!=null)
    const firstPoint=visible[0],lastPoint=visible.at(-1)
    const endTime=Math.max(lastPoint[0],Math.min(e.end||row.observed,row.observed))
    const startTime=Math.min(e.start||points[0][0],points[0][0])
    const best=Math.min(...visible.map(p=>p[1])),worst=Math.max(...visible.map(p=>p[1]))
    const span=worst-best
    const step=[2,5,10,20,25,50,100,200,500,1000,2000,5000,10000,50000,100000,1000000,10000000,100000000,250000000].find(n=>n*3>=span)||500000000
    const first=Math.max(1,Math.floor((best-1)/step)*step)
    const last=Math.min(page.arena?999999999:100,Math.max(first+step*2,Math.ceil(worst/step)*step))
    const W=wide?1610:730,H=wide?326:310,L=Math.max(88,('T'+last).length*18+25),R=W-75,T=28,B=H-70
    const x=t=>L+(R-L)*(t-startTime)/Math.max(1,endTime-startTime)
    const y=r=>T+(B-T)*(r-first)/Math.max(1,last-first)
    let lines='',dots='',labels=''
    const text=(tx,ty,t,cls='')=>'<text class="'+cls+'" x="'+tx+'" y="'+ty+'">'+t+'</text>'
    const line=(a,b,c,d,cls)=>'<line class="'+cls+'" x1="'+a+'" y1="'+b+'" x2="'+c+'" y2="'+d+'"/>'
    const ticks=[first]
    for(let r=Math.ceil((first+1)/step)*step;r<last;r+=step)if(r-first>step*.55&&last-r>step*.55)ticks.push(r)
    ticks.push(last)
    for(const value of ticks){
      lines+=line(L,y(value),R,y(value),'w-rule')
      labels+=text(L-15,y(value)+10,rank(value),'w-axis')
    }
    const count=wide?8:3
    for(let i=0;i<=count;i++){
      const at=startTime+(endTime-startTime)*i/count
      labels+=text(x(at),H-20,time(at,endTime-startTime<day?'clock':'date'))
    }
    let previous=null,exited=false
    for(const p of points){
      if(p[1]==null){exited=true;continue}
      const xx=x(p[0]), yy=y(p[1])
      if(previous){
        const x0=x(previous[0]),y0=y(previous[1])
        lines+=line(x0,y0,xx,yy,exited?'w-gap':'w-rank')
        if(exited)labels+=text((x0+xx)/2,(y0+yy)/2+9,'榜外','w-out')
      }else if(exited)labels+=text((L+x(firstPoint[0]))/2,(T+B)/2,'榜外','w-out')
      dots+='<circle cx="'+xx+'" cy="'+yy+'" r="'+(p===lastPoint?10:7)+'"/>'
      previous=p
      exited=false
    }
    if(exited)labels+=text((R+x(lastPoint[0]))/2,(T+B)/2,'榜外','w-out')
    return '<div class="w-trend">'+label('名次走势')+'<svg viewBox="0 0 '+W+' '+H+'">'+
      lines+dots+labels+'</svg></div>'
  }

  function section(row){
    let content=intro(row)
    if(row.player&&full)content+=table(row.records)
    else if(row.player){
      const trend=row.points.filter(p=>p[1]!=null).length>1
      const wide=!trend||row.records.length<2
      if(trend||row.records.length)content+='<div class="w-detail'+(wide?' w-wide':'')+'">'+
        (trend?graph(row,wide):'')+(row.records.length?table(row.records):'')+'</div>'
    }
    return '<section>'+content+'</section>'
  }

  function term(period){
    const year=t=>new Date(t+page.zone*hour).getUTCFullYear()
    const show=[period.start,period.end].some(t=>t&&year(t)!==page.year)
    const date=t=>t?(show?time(t,'long').slice(0,10):time(t,'date')):'—'
    const duration=(period.start||period.end)?date(period.start)+'–'+date(period.end):''
    const title=img(period.banner,'w-poster')+'<div class="w-event-name"><div>'+label('#'+period.id,'w-seq')+
      label(duration)+'</div><strong>'+esc(period.title)+'</strong></div>'
    const values=period.outside?label('全部榜外','w-away'):period.rows.map(r=>{
      const song=!!(r.music||r.band)
      const score=r.score!=null?label(number(r.rank),'w-result-rank')+label(fmt(r.score)+suffix,'w-result-score'):
        label(r.state==='未进前百'?'榜外':esc(r.state),'w-result-missing')
      return '<div class="w-result'+(song?'':' w-total')+'">'+img(r.cover,'w-jacket')+
        label(esc(r.title),'w-track')+score+'</div>'
    }).join('')
    return '<article class="w-term'+(period.outside?' w-compact':'')+'"><div class="w-event">'+title+
      '</div><div class="w-scores">'+values+'</div></article>'
  }

  function group(h){
    const origins=h.origins?.length?'<div class="w-origin">'+h.origins.map(o=>label(esc(o))).join('')+'</div>':''
    return '<section><div class="w-profile-head">'+identity(h.player)+origins+who+'</div>'+
      '<div class="w-seasons">'+h.periods.map(term).join('')+'</div></section>'
  }

  main.className='broad watch w-'+page.kind
  main.innerHTML=history?page.histories.map(group).join(''):heading(e)+page.sections.map(section).join('')
  await document.fonts.ready
  if(history&&main.offsetHeight>main.offsetWidth*3){
    const single=main.offsetHeight
    main.classList.add('w-dual')
    if(main.offsetHeight>single*.8)main.classList.remove('w-dual')
  }
  // Fit isolated numbers without shrinking the full sheet, including exact 64-bit scores.
  for(const cell of main.querySelectorAll('.w-result-score,.w-line>*,.w-grade>strong,.w-result-rank,.w-place')){
    if(cell.clientWidth&&cell.scrollWidth>cell.clientWidth)
      cell.style.fontSize=(parseFloat(getComputedStyle(cell).fontSize)*cell.clientWidth/cell.scrollWidth*.97)+'px'
  }
}
