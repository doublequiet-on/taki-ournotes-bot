const sheet = document.getElementById('sheet');
const {season, region:server, label:region, offset, zone, solo:single, status:statusText, bands} = window.__TAKI__;
const before = statusText === '尚未开始';
sheet.style.setProperty('--count', bands.length);
const attr = {0:'原曲属性',1:'红色',2:'蓝色',3:'绿色',4:'黄色',5:'紫色',99:'全属性'};
const tasks = ['原曲任务','COMBO','LUCK','JUST'];
function time(ms,year=false) {
  const stamp = new Date(ms+offset*3600000).toISOString().slice(year?0:5,16).replaceAll('-','/').replace('T',' ');
  return '<time datetime="'+new Date(ms).toISOString()+'"><span class="date">'+stamp.split(' ')[0]+'</span> <span class="clock">'+stamp.split(' ')[1]+'</span></time>';
}
function interval(r,full=false) {
  return '<div class="interval">'+time(r.startAt,full)+'<span class="to">至</span>'+time(r.endAt,full)+'</div>';
}

function rig() {
  const grid = Array.from({length:20},(_,i)=>'M'+(i*50)+' 0l25 17 25-17').join('');
  // Three banks of lights. No part of this background changes the angle of the text.
  const banks = [[207,.45,0],[380,.97,1],[553,.51,2]].map(([left,opacity,k])=>{
    const spots = [0,1,2].map(i=>{
      const a= k===0?18+i*4 : k===1?10+i*9:-13-i*5;
      return '<g transform="translate('+(i*45)+' 33) rotate('+a+')" opacity="'+[.8,1,.83][i]+'">'+
        '<path fill="url(#ray)" d="M-12 0H12L117 267H-117Z"/><path fill="url(#ray)" d="M-3 0H3L39 230H-39Z"/>'+
        '<path fill="#131a33" stroke="#53618f" stroke-width="1" d="M-10 -23H10L14 -4L10 1H-10L-14 -4Z"/>'+
        '<ellipse fill="url(#bloom)" rx="87" ry="40"/><ellipse fill="url(#bloom)" rx="36" ry="19"/>'+
        '<ellipse fill="#f5fdff" rx="9" ry="4"/><ellipse fill="url(#bloom)" rx="84" ry="2"/></g>';
    }).join('');
    return '<g transform="translate('+left+' 0)" opacity="'+opacity+'">'+spots+'</g>';
  }).join('');
  return '<svg class="rig" aria-hidden="true" viewBox="0 0 1080 360"><defs>'+
    '<filter color-interpolation-filters="sRGB" id="pink"><feFlood flood-color="#ffa4c9"/><feComposite operator="in" in2="SourceAlpha"/><feComponentTransfer><feFuncA type="gamma" amplitude="1.30" exponent="1.74" offset="0"/></feComponentTransfer></filter><filter color-interpolation-filters="sRGB" id="gold"><feFlood flood-color="#ffcf85"/><feComposite operator="in" in2="SourceAlpha"/><feComponentTransfer><feFuncA type="gamma" amplitude="1.30" exponent="1.74" offset="0"/></feComponentTransfer></filter><filter color-interpolation-filters="sRGB" id="cyan"><feFlood flood-color="#89e3f3"/><feComposite operator="in" in2="SourceAlpha"/><feComponentTransfer><feFuncA type="gamma" amplitude="1.30" exponent="1.74" offset="0"/></feComponentTransfer></filter>'+
    '<filter id="starpink" color-interpolation-filters="sRGB"><feFlood flood-color="#ffc2da"/><feComposite operator="in" in2="SourceAlpha"/><feComponentTransfer><feFuncA type="linear" slope="1.60"/></feComponentTransfer></filter><filter id="stargold" color-interpolation-filters="sRGB"><feFlood flood-color="#ffdb9c"/><feComposite operator="in" in2="SourceAlpha"/><feComponentTransfer><feFuncA type="linear" slope="1.60"/></feComponentTransfer></filter><filter id="starcyan" color-interpolation-filters="sRGB"><feFlood flood-color="#a3edf6"/><feComposite operator="in" in2="SourceAlpha"/><feComponentTransfer><feFuncA type="linear" slope="1.60"/></feComponentTransfer></filter><linearGradient id="ray" x2="0" y2="1"><stop stop-color="#91cbff" stop-opacity=".30"/><stop offset=".55" stop-color="#81acff" stop-opacity=".06"/><stop offset="1" stop-color="#7195ff" stop-opacity="0"/></linearGradient>'+
    '<radialGradient id="bloom"><stop stop-color="#effdff"/><stop offset=".23" stop-color="#96e3ff" stop-opacity=".56"/><stop offset="1" stop-color="#768fff" stop-opacity="0"/></radialGradient>'+
    '</defs><g transform="translate('+(single?247:145)+' 14)"><g fill="none" stroke="#9fbce9" opacity=".18" stroke-width="1.4"><path d="'+grid+'M0 0H1000M0 17H1000M0 21H1000"/></g>'+banks+'</g></svg>';
}
function seasonMeta(){
  return '<strong class="seasonName">第 '+season.season+' 赛季</strong><b class="seasonState">'+statusText+'</b>';
}
function header(){
  const meta=single?seasonMeta():'';
  return rig()+'<header><div class="headline"><h1>激奏舞台</h1>'+meta+
    '<div class="region"><strong>'+region+'</strong><span>'+zone+'</span></div></div>'+interval(season,true)+'</header>';
}
function icon(kind,id,label) {
  return '<img src="media/'+(server==='jp'?'':'intl-')+kind+'-'+id+'.png" alt="'+label+'">';
}
function bandLogo(b){
  if(!(b.id>=1 && b.id<=5))return '<div class="band">'+b.name+'</div>';
  return '<div class="band" data-band="'+b.id+'">'+icon('logo',b.id,b.name)+
    '</div>';
}
function attribute(r){
  const label=attr[r.musicType]||'未确认';
  return '<div class="attribute">'+([1,2,3,4,5].includes(r.musicType)?icon('type',r.musicType,label):'')+'<b>'+label+'</b></div>';
}
function missionTitle(mark) {
  const pack=server==='jp'?'jp':'intl';
  return '<img class="wordmark" alt="'+mark+'" src="wordmarks/'+pack+'-'+mark.toLowerCase()+'.png">';
}
function condition(r,shared=false) {
  const marks=r.missions.map(n=>tasks[n]||'未确认');
  const icons=r.missions.map((m,i)=>m>=1&&m<=3?icon('mission',m,marks[i]):'');
  const tasksRow=marks.every(n=>n===marks[0]) && icons.every(Boolean)
    ? '<div class="missions"><div class="symbols">'+icons.join('')+'</div>'+(single?missionTitle(marks[0]):'')+'</div>'
    : '<div class="mixed">'+marks.map((name,i)=>'<div>'+icons[i]+(icons[i]&&!single?'':'<b>'+name+'</b>')+'</div>').join('')+'</div>';
  return '<div class="condition">'+(shared?'':attribute(r))+tasksRow+'</div>';
}
function period(r){
  return '<div class="period">'+time(r.startAt)+'<span class="to">至</span>'+time(r.endAt)+'</div>';
}
function column(future) {
  const slots=bands.map(b=>future?b.next[0]:b.current);
  const shared=slots[0] && slots.every(r=>r && r.startAt===slots[0].startAt && r.endAt===slots[0].endAt);
  const oneType=shared && slots.every(r=>r.musicType===slots[0].musicType);
  const phase=future?(before?'首轮':'下一轮'):(bands.every(b=>b.current&&!b.next.length)?'最后一轮':'本轮');
  const title='<div class="columnTitle"><div class="cap"><h2>'+phase+'</h2>'+
    (oneType?attribute(slots[0]):'')+'</div>'+(shared?period(slots[0]):'')+'</div>';
  const rows=slots.map((r,i)=>{
    const blank=!bands[i].hasRules?'暂无轮换资料':future?'本季无后续轮换':'暂无生效轮换';
    return '<div class="cell">'+(r?(shared?'':period(r))+condition(r,oneType):'<span>'+blank+'</span>')+'</div>';
  });
  return '<section class="round '+(future?'upcoming':'active')+(oneType?' grouped':' individual')+'">'+title+rows.join('')+'</section>';
}
function overview(){
  const current=bands.some(b=>b.current), next=bands.some(b=>b.next.length);
  const heading='<div class="columnTitle">'+seasonMeta()+'</div>';
  const teams='<section class="teams">'+heading+bands.map(b=>'<div class="cell">'+bandLogo(b)+'</div>').join('')+'</section>';
  return '<div class="overview '+(current&&next?'both':'one')+'">'+teams+
    (current?column(false):'')+(next?column(true):'')+'</div>';
}
function solo(b){
  const preview=!b.current && before && b.next.length>0;
  const current=preview?b.next[0]:b.current, identity=bandLogo(b);
  const upcoming=preview?b.next.slice(1):b.next;
  const row=r=>'<div class="next">'+period(r)+condition(r)+'</div>';
  const cap=preview?'首轮':current&&!b.next.length?'最后一轮':'本轮';
  const later=upcoming.length?'<section class="later"><h2>'+(current?'后续轮换':'即将开始')+'</h2>'+upcoming.map(row).join('')+'</section>':'';
  const hero=current?'<section class="hero '+(preview?'upcoming':'active')+'">'+identity+
    '<div class="focus"><div class="cap"><h2>'+cap+'</h2>'+attribute(current)+'</div>'+period(current)+'</div>'+
    condition(current,true)+'</section>':'<section class="standby">'+identity+'</section>';
  return '<div class="solo">'+hero+later+'</div>';
}
sheet.dataset.region=server;
sheet.dataset.state=statusText;
sheet.innerHTML=header()+(single?solo(bands[0]):overview());
