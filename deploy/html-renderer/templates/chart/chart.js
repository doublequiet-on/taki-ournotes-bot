'use strict';
const el = id => document.getElementById(id);
const {song,info,options:sample,notice}=window.__TAKI__;
const audit = {notes:[], columns:[], spans:[], ties:[], times:[], cuts:[], texts:[]};
const face = '"Roboto Variable","Noto Sans SC Variable",sans-serif';
const color = name => getComputedStyle(document.documentElement).getPropertyValue('--'+name).trim();
const lane = color('lane'), base = color('base'), ink = color('paper');
const edge = color('edge');
const leftAccent = color('current'), rightAccent = '#efa3cf';
const {events, end} = song;
const bpms = events.bpm;
const durations = sample.seconds ?? events.skill.map(()=>5);
const pad = n=>String(n).padStart(2,'0');
function fmt(ms) {
  const tenths=Math.round(ms/100);
  return Math.floor(tenths/600)+':'+pad(Math.floor(tenths/10)%60)+'.'+tenths%10;
}

const numeric = n => typeof n.pos==='number' && typeof n.size==='number';
const flipped = p=>sample.mirror?24-p.pos-p.size:p.pos;
const p0 = 168, width = 384, step = 720, beat = 144, trackTop = 84, bottomGap = 84;
const perColumn = events.sig.length===1&&events.sig[0].sig.join('/')==='3/4'?8:11;
const canvas=el('tracks'), g=canvas.getContext('2d',{alpha:false,willReadFrequently:true});

function secondsAt(tick) {
  let ms=0;
  for (const [i,row] of bpms.entries()) {
    const stop=bpms[i+1]?.t;
    if (stop===undefined || stop>tick)
      return (Math.round(ms)+Math.floor((tick-row.t)*60000/(row.bpm*480)))/1000;
    ms+=(stop-row.t)*60000/(row.bpm*480);
  }
}
function skillEnd(start,seconds,tempos=bpms) {
  let cursor=start, bpm=tempos.findLast(e=>e.t<=start).bpm;
  for (const row of tempos) {
    if(row.t<=start) continue;
    const delta=(row.t-cursor)/(8*bpm);
    if(seconds<=delta) break;
    seconds-=delta;
    cursor=row.t;
    bpm=row.bpm;
  }
  return cursor+seconds*bpm*8;
}
function countAt(ms) {
  const times=song.judgmentsMs;
  let lo=0,hi=times.length;
  while(lo<hi) {
    const k=(lo+hi)>>1;
    if(times[k]<=ms) lo=k+1;
    else hi=k;
  }
  return lo;
}
function measures() {
  const result=[];
  for(let t=0;t<end;) {
    const [n,d]=events.sig.findLast(e=>e.t<=t).sig;
    const unit=1920/d;
    const next=Math.min(end,t+unit*n,events.sig.find(e=>e.t>t)?.t??end);
    result.push({t,next,unit,index:result.length+1});
    t=next;
  }
  return result;
}
const fullBars=measures();
const columns=[];
const columnCount=bpms.length>1
  ?Math.min(fullBars.length,Math.max(7,Math.round(end/(perColumn*1920))))
  :Math.ceil(fullBars.length/perColumn);
// Trim only complete, empty count-in bars when that gives full-height columns.
// The chart clock keeps the original ticks, including the count-in.
const excess=fullBars.length%columnCount;
const firstEvent=Math.min(...song.notes.map(n=>n.node?n.node[0].t:n.t),...events.skill,
  ...events.fever.map(e=>e[0]),...bpms.slice(1).map(e=>e.t));
const trim=events.sig.length===1&&bpms.length===1&&fullBars[excess].t<=firstEvent?excess:0;
const bars=fullBars.slice(trim);
audit.countIn={bars:trim,firstEvent,from:bars[0].t};
// Column boundaries share a single clock. If a boundary falls inside a bar,
// draw that bar on both sides with unchanged beat phase and one set of labels.
const start=bars[0].t;
const boundary=i=>start+(end-start)*i/columnCount;
const height=Math.round((end-start)*beat/(480*columnCount));
const bottom=trackTop+height;
for(let i=0;i<columnCount;i++){
  const lo=boundary(i),hi=boundary(i+1);
  const group=bars.filter(b=>b.t<hi&&b.next>lo);
  columns.push({group,lo,hi,x:step*i+p0});
}
function rect(x,y,w,h,c) {
  g.fillStyle=c;g.fillRect(x,y,w,h);
}
function line(x1,y1,x2,y2,c,w=2) {
  g.beginPath();g.moveTo(x1,y1);g.lineTo(x2,y2);
  g.strokeStyle=c;g.lineWidth=w;g.stroke();
}
function label(str,x,y,size,fill=ink,weight=600,align='center',maxWidth) {
  g.font=weight+' '+size+'px '+face;
  g.textAlign=align;g.textBaseline='middle';g.fillStyle=fill;
  if(maxWidth) {
    const width=g.measureText(str).width;
    if(width>maxWidth)g.font=weight+' '+Math.floor(size*maxWidth/width)+'px '+face;
  }
  const m=g.measureText(str);
  y+=Math.round((m.actualBoundingBoxAscent-m.actualBoundingBoxDescent)/2);
  audit.texts.push({text:String(str),left:x-m.actualBoundingBoxLeft,right:x+m.actualBoundingBoxRight,
    top:y-m.actualBoundingBoxAscent,bottom:y+m.actualBoundingBoxDescent});
  g.fillText(str,x,y);
}
const tempoColor='#ffd38c';
const bpmText=value=>String(Number(value.toFixed(3)));

const sideWidth=864;
const itemWidth=step*columns.length;
function gradient(x,y,u,v,stops) {
  const c=g.createLinearGradient(x,y,u,v);
  for(const [pos,fill] of stops)c.addColorStop(pos,fill);
  return c;
}
function horizontal(x,w,...fills) {
  return gradient(x,0,x+w,0,fills.map((c,i)=>[i/(fills.length-1),c]));
}
function shape(pts,fill) {
  g.beginPath();
  for(const [x,y] of pts)g.lineTo(x,y);
  g.closePath();g.fillStyle=fill;g.fill();
}
function halo(x,y,r,col) {
  const z=g.createRadialGradient(x,y,0,x,y,r);z.addColorStop(0,col);z.addColorStop(1,col.slice(0,7)+'00');
  rect(x-r,y-r,2*r,2*r,z);
}
// The source clock and all plot coordinates remain local to the stave.
const MEDIA = {notes:'notes.png',[song.id]:song.cover,
  COMBO:'assets/gekisou-combo.png',JUST:'assets/gekisou-just.png',LUCK:'assets/gekisou-luck.png'};
const sideMedia={badge:'ratings/difficulty-'+song.difficulty.toLowerCase()+'.png'};
if(info.mark)sideMedia.mark=info.mark==='crychic'?'marks/crychic-source.png':'ratings/header/logo-'+info.mark+'.png';
if(info.attr)sideMedia.attr='assets/attr'+info.attr+'.png';
// Same proportions and highlights as the jacket on the song detail page.
function sleeve(cover,L,accent) {
  const u=2.2,x=L+31,y=93;
  g.save();g.translate(x,y);g.scale(u,u);
  const ring=(radius,stroke,width,fill)=>{
    g.beginPath();g.arc(177,126,radius,0,Math.PI*2);
    if(fill){g.fillStyle=fill;g.fill()}
    if(stroke){g.strokeStyle=stroke;g.lineWidth=width;g.stroke()}
  };
  const surface=g.createConicGradient(-68*Math.PI/180,177,126);
  for(const [a,c] of [[0,'#0c1127'],[18,'#182343'],[33,'#101729'],[55,accent],[62,'#2c4963'],[83,'#0c1124'],[104,'#182441'],[127,'#819cb4'],[145,'#101326'],[200,'#0b0e21'],[256,'#162546'],[310,'#7383a6'],[360,'#0c1127']])surface.addColorStop(a/360,c);
  g.save();g.shadowColor='#050b1fc9';g.shadowBlur=55;g.shadowOffsetY=28;
  ring(126,null,0,'#101526');g.restore();
  ring(122,'#bdd3e8a1',.9,surface);
  for(let i=78;i<119;i+=2.15)ring(i,'#b8d5ff18',.5);
  ring(117,'#bfd5ff50',.9);
  g.save();g.shadowColor='#070d21d0';g.shadowBlur=49;g.shadowOffsetY=23;
  rect(-14,-5,270,262,gradient(-14,-5,256,257,[[0,'#daeafa'],[.35,'#7895b4'],[.67,'#18283e'],[1,'#537799']]));
  g.restore();
  rect(-14,-5,16,262,gradient(-14,0,2,0,[[0,'#070d2180'],[.125,'#bacce090'],[.25,'#0e142b'],[.63,'#4c627b'],[.75,'#141d34'],[1,'#13192e29']]));
  g.lineWidth=1;g.strokeStyle='#bbd8ffb8';g.strokeRect(-13.5,-4.5,269,261);
  rect(-8,-5,249,1.4,gradient(-8,0,241,0,[[0,'#d5ffff00'],[.16,'#ffffff'],[.74,'#ffffff00']]));
  rect(-1,-1,254,254,'#0b173189');g.drawImage(cover,0,0,252,252);g.restore();
  audit.cover=[x,y,252*u];
}
const typeColor={COMBO:'#7e3d6e',JUST:'#226478',LUCK:'#825f37'};
function heading(images) {
  const cover=images[song.id], w=sideWidth, h=bottom+bottomGap, L=84, R=w-L, W=R-L;
  const compact=h<4250;
  const vals=bpms.map(r=>r.bpm), lo=Math.min(...vals), hi=Math.max(...vals);
  const bpm=bpmText(lo)+(hi!==lo?'–'+bpmText(hi):'');
  const seconds=sample.seconds?durations.join(' / ')+' 秒':'每段 '+durations[0]+' 秒';
  const print=(str,x,cy,max,font,weight=600,fill=ink,align='left')=>{
    g.textAlign='left';g.textBaseline='alphabetic';g.font=weight+' '+font+'px '+face;
    const size=Math.min(font,Math.floor(font*max/(g.measureText(str).width+2)));
    g.font=weight+' '+size+'px '+face;
    const m=g.measureText(str),span=m.actualBoundingBoxLeft+m.actualBoundingBoxRight;
    const xx=Math.round(x+m.actualBoundingBoxLeft-(align==='right'?span:align==='center'?span/2:0));
    const yy=Math.round(cy+(m.actualBoundingBoxAscent-m.actualBoundingBoxDescent)/2);
    g.fillStyle=fill;g.fillText(str,xx,yy);
    audit.head.push({text:String(str),size,left:xx-m.actualBoundingBoxLeft,right:xx+m.actualBoundingBoxRight,top:yy-m.actualBoundingBoxAscent,bottom:yy+m.actualBoundingBoxDescent});
  };
  const fit=(img,name,x,cy,mw,mh)=>{
    const factor=Math.min(mw/img.width,mh/img.height);
    const ww=Math.round(factor*img.width),hh=Math.round(factor*img.height);
    let yy=Math.round(cy-hh/2);
    // The artist marks ship on canvases with unequal transparent margins.
    // Align the paint bounds of each rendered logo with the jacket spine and the ID.
    if(name==='band'){
      const probe=document.createElement('canvas');
      probe.width=ww;probe.height=hh;
      const ctx=probe.getContext('2d',{willReadFrequently:true});
      ctx.imageSmoothingQuality='high';ctx.drawImage(img,0,0,ww,hh);
      const alpha=ctx.getImageData(0,0,ww,hh).data;
      let left=ww,top=hh,bottom=0;
      for(let row=0;row<hh;row++)for(let col=0;col<ww;col++){
        if(alpha[(row*ww+col)*4+3]<=32)continue;
        left=Math.min(col,left);top=Math.min(row,top);bottom=Math.max(row+1,bottom);
      }
      if(bottom<=top)throw new Error('Empty artist mark: '+info.band);
      x-=left;yy=Math.round(cy-(top+bottom)/2);
      audit.artist={band:info.band,visibleLeft:x+left,visibleCenterY:yy+(top+bottom)/2};
    }
    g.drawImage(img,x,yy,ww,hh);
    audit.icons.push({name,left:x,right:x+ww,top:yy,bottom:yy+hh});
  };
  const accent=info.mark==='crychic'?'#78cdb2':'#7babba';
  const labelColor='#dfe6f7',sub='#b8c7e3';
  g.save();g.beginPath();g.rect(0,0,w,h);g.clip();g.imageSmoothingQuality='high';
  rect(0,0,w,h,base);
  rect(0,0,w,1210,gradient(40,0,742,1200,[[0,color('panel')],[.49,'#192344'],[.82,'#191b36'],[1,color('purple')]]));
  halo(102,110,996,accent+'82');
  shape([[0,0],[480,0],[0,953]],gradient(91,158,407,326,[[0,'#c7dfff02'],[.96,'#c7dfff20'],[1,'#c7dfff17']]));
  rect(0,632,w,578,gradient(0,632,0,1210,[[0,'#1b1e3a00'],[1,'#15193690']]));
  sleeve(cover,L,accent);
  if(info){
    if(images.attr)fit(images.attr,'attribute',L-2,822,121,121);
    if(images.mark)fit(images.mark,'band',L,1050,355,186);
    else print(info.band,L,1050,355,72,580);
  }
  const indent=images.attr?155:0;
  print(song.title,L+indent,822,W-indent,158,675);
  rect(L,948,W,2,horizontal(L,W,'#ccedff6e','#ccedff2e','#ccedff00'));
  print('#'+song.id,R,1050,313,66,445,sub,'right');
  rect(0,1210,w,288,gradient(0,1210,w,1280,[[0,'#182949'],[.57,'#1a2240'],[1,'#251e3b']]));
  rect(0,1210,w,3,gradient(0,0,w,0,[[0,'#99b5ee3a'],[.18,accent],[.25,'#d8f6ff'],[.62,'#b7d3ff4a'],[1,'#99b5ee2c']]));
  rect(0,1498,w,2,'#99b5ee3c');
  fit(images.badge,'difficulty',L-2,1354,344,106);
  print(song.level,L+376,1354,142,126,630);
  if(sample.mirror)print('镜像',R,1354,140,66,590,color('glint'),'right');
  const metric=(name,val,y)=>{
    print(name,L,y,249,74,455,sub);
    print(val,R,y,bpm.length>6&&name==='BPM'?480:417,128,565,ink,'right');
  };
  metric('Note',String(song.count),1670);
  metric('BPM',bpm,1886);
  const sy=2185;
  rect(0,2040,w,2,'#a6c6ed37');
  print('技能',L,sy,235,77,565,labelColor);
  if(!sample.seconds)print(seconds,R,sy,451,77,495,sub,'right');
  const strip=(top,length)=>{
    rect(0,top,w,length,horizontal(0,w,'#5b78a518','#8d94c20e'));
    rect(0,top,w,2,'#afcafa25');rect(0,top+length,w,2,'#afcafa1f');
  };
  const pitch=compact?133:154, first=sy+100;
  strip(first,events.skill.length*pitch);
  events.skill.forEach((start,i)=>{
    const y=first+pitch*(i+.5);
    print('S'+(i+1),L,y,122,71,565,color('glint'));
    print(fmt(secondsAt(start)*1000),sample.seconds?L+172:R,y,261,69,475,ink,sample.seconds?'left':'right');
    if(sample.seconds)print(durations[i]+'s',R,y,197,76,555,ink,'right');
  });
  const by=first+events.skill.length*pitch+(compact?129:167);
  print('激奏段',L,by,306,77,565,labelColor);
  strip(by+100,song.missions.length*pitch);
  function mission(m,i,cx,y,size){
    g.fillStyle=typeColor[m];
    g.beginPath();g.arc(cx,y,size*.45,0,Math.PI*2);g.fill();
    fit(images[m],'mission'+i,cx-Math.round(size/2),y-(m==='LUCK'?0:1),size,size);
  }
  song.missions.forEach((m,i)=>{
    const y=by+100+pitch*(i+.5);
    const [start,stop]=events.fever[i]?.map(t=>fmt(secondsAt(t)*1000))??['—','—'];
    mission(m,i,L+48,y,100);
    print(m,L+108,y,195,56,530);
    print(start,R-224,y,165,54,465,sub,'right');
    print('–',R-193,y,42,51,400,sub,'center');
    print(stop,R,y,165,54,465,sub,'right');
  });
  rect(w-2,0,2,h,gradient(0,0,0,h,[[0,'#b2d9ff68'],[.46,'#8192c535'],[1,'#8391ad23']]));
  g.restore();
  audit.summary=[song.title,...(info?[info.band]:[]),'#'+song.id,song.difficulty,String(song.level),...(sample.mirror?['镜像']:[]),String(song.count),'Note',bpm,'BPM','技能',seconds];
}

function scaleLabel(x,cy,point,compact=false) {
  label(fmt(point.ms),x-(compact?39:23),cy,compact?24:27,'#b4c4e0',530,'right');
  label(point.count,x+width+(compact?40:26),cy,compact?30:37,ink,740,'left');
}

function spreadRows(rows) {
  const groups=[];
  let height=0;
  for(const row of rows) {
    row.offset=height+row.h/2;
    height+=row.h;
    groups.push({sum:row.cy-row.offset,n:1});
    while(groups.length>1) {
      const a=groups.at(-2),b=groups.at(-1);
      if(a.sum/a.n<=b.sum/b.n)break;
      groups.pop();a.sum+=b.sum;a.n+=b.n;
    }
  }
  let i=0;
  for(const {sum,n} of groups) {
    const start=Math.min(bottom+bottomGap-height-5,Math.max(5,sum/n));
    for(let j=0;j<n;j++,i++)rows[i].display=start+rows[i].offset;
  }
}

function variableScale(col,idx,points,changes,compact) {
  const {x,y}=col;
  const mark=(e,side,cy)=>{
    const anchor=y(e.t);
    const start=side<0?x:x+width;
    if(compact)line(start+side*1.25,anchor,start+side*33,cy,tempoColor,1.6);
    const cx=start+side*(compact?39:18);
    label(bpmText(e.bpm)+' BPM',cx,cy,compact?18.5:22,tempoColor,740,side<0?'right':'left');
    (audit.tempos??=[]).push({col:idx,t:e.t,bpm:e.bpm,side,anchor,cy,box:audit.texts.at(-1)});
  };
  for(const e of changes) {
    const cy=y(e.t);
    line(x+2,cy,x+width-2,cy,compact?'#a38f74':tempoColor,compact?1.5:3);
    if(!compact)line(x-10,cy,x-2,cy,tempoColor,3);
  }
  if(!compact) {
    for(const point of points)scaleLabel(x,y(point.t),point);
    for(const e of changes) {
      const cy=y(e.t);
      const near=points.find(p=>Math.abs(y(p.t)-cy)<32);
      mark(e,-1,near?y(near.t)+(cy<y(near.t)?-42:42):cy);
    }
    return;
  }
  const rows=[];
  const all=[...points,...changes].sort((a,b)=>a.t-b.t);
  for(let i=0;i<all.length;i++) {
    const a=all[i],b=all[i+1];
    if(a.bpm===undefined) {
      rows.push({point:a,cy:y(a.t),h:32});
    } else if(b?.bpm!==undefined&&y(a.t)-y(b.t)<21) {
      rows.push({a,b,cy:(y(a.t)+y(b.t))/2,h:21});
      i++;
    } else rows.push({a,cy:y(a.t),h:21});
  }
  spreadRows(rows.reverse());
  for(const {a,b,point,cy,display} of rows.reverse()) {
    if(point) {
      line(x-1.25,cy,x-33,display,'#98a8ca',1.6);
      line(x+width+1.25,cy,x+width+33,display,'#98a8ca',1.6);
      scaleLabel(x,display,point,true);
    } else {
      mark(a,-1,display+(b?2:0));
      if(b)mark(b,1,display-2);
    }
  }
}

// These rails have a single horizontal colour profile. Repeat its one-pixel
// scanline to keep tall flat runs identical instead of dithering every row.
function lanePaint(x,w,...fills){
  const row=document.createElement('canvas');
  row.width=w;row.height=1;
  const ctx=row.getContext('2d');
  ctx.fillStyle=horizontal(0,w,...fills);ctx.fillRect(0,0,w,1);
  const paint=g.createPattern(row,'repeat');
  paint.setTransform(new DOMMatrix().translate(x,0));
  return paint;
}

function drawGrid(col,idx) {
  const {x,y,lo,hi,group}=col;
  const last=hi===end;
  const changes=bpms.filter(e=>e.t>=lo&&(e.t<hi||last&&e.t===end));
  const crowded=list=>list.some((e,i)=>i&&y(list[i-1].t)-y(e.t)<34);
  const compact=bpms.length>1&&(crowded(changes)||crowded(group));
  const tickLength=compact?0:9;
  const high=y(hi);
  const floor=lanePaint(x,width,'#151e34',lane,'#0e1424',lane,'#151e34');
  rect(x,high,width,bottom-high,floor);
  for(let n=0;n<6;n++){
    if(n%2)rect(x+n*64,high,64,bottom-high,'#677bba0c');
    if(n)line(x+n*64,high,x+n*64,bottom,n===3?'#455278':'#26314a',n===3?2:1);
  }
  for(const measure of group) {
    const a=Math.max(lo,measure.t),b=Math.min(hi,measure.next);
    if(measure.index%2===0)rect(x,y(b),width,y(a)-y(b),'#6489cb0c');
    for(let t=measure.t+measure.unit;t<b;t+=measure.unit){
      if(t<lo)continue;
      line(x,y(t),x+width,y(t),'#35405d',1.5);
      for(const k of [0,width-13])rect(x+k,y(t)-1,13,2,'#7185a9');
    }
    if(measure.t<lo)continue;
    const major=measure.index%4===1&&!compact;
    line(x-tickLength,y(measure.t),x+width+tickLength,y(measure.t),major?'#9bb0d6':'#62759c',major?3:2);
  }
  for(const k of [0,1]){
    const s=x+k*width;
    rect(s-(k?20:0),high,20,bottom-high,lanePaint(s-(k?20:0),20,...(k?['#557abc00','#83adff1c']:['#83adff1c','#557abc00'])));
  }
  line(x,high,x+width,high,edge);
  if(group[0].t<lo)line(x,bottom,x+width,bottom,edge);
  for(const colX of [x,x+width])line(colX,high,colX,bottom,edge,2.5);
  const points=group.filter(m=>m.t>=lo).map(m=>[m.index,m.t]);
  if(last)points.push([null,end]);
  const readings=points.map(([bar,t])=>{
    const ms=Math.round(secondsAt(t)*1000);
    return {col:idx,t,ms,bar,count:countAt(ms)};
  });
  audit.times.push(...readings);
  if(bpms.length>1)variableScale(col,idx,readings,changes,compact);
  else for(const point of readings)scaleLabel(x,y(point.t),point);
  audit.columns.push({x,lo,hi,y0:bottom,y1:high});
}
function markerRibbon(isSkill,i,cx,lift,images) {
  const right=!isSkill, dir=right?1:-1, m=right?song.missions[i]:null;
  const tint=isSkill?'#60e2ed':'#fb8ac4', hi=isSkill?'#d6fcff':'#ffe3f5';
  const a=isSkill?'#14697d':'#813761', mid=isSkill?'#228198':'#a33c72';
  const ink=isSkill?'#e3fdff':'#fff3fa';
  const iconColor={COMBO:'#dc599b',JUST:'#31bdd9',LUCK:'#efa942'}[m];
  // Coordinates run outwards from the rail. Text keeps its normal reading direction.
  g.save();g.translate(cx,lift);g.scale(dir,1);
  g.beginPath();g.rect(11,-61,155,122);g.clip();
  const shine=(xy,u,v,fade)=>{
    g.save();g.translate(...xy);g.scale(u,v);
    const light=g.createRadialGradient(0,0,0,0,0,1);
    light.addColorStop(0,fade);light.addColorStop(1,fade.slice(0,7)+'00');
    rect(-1,-1,2,2,light);g.restore();
  };
  shine([10,0],164,58,tint+'40');
  rect(11,-31,155,62,gradient(11,0,166,0,[[0,mid+'e0'],[.52,a+'9f'],[.96,a+'0c'],[1,a+'00']]));
  shape([[11,-31],[153,-31],[11,-7]],horizontal(11,142,hi+'33',tint+'1a',tint+'00'));
  shape([[11,-31],[163,-31],[11,-28]],horizontal(11,154,hi+'a3',tint+'85',tint+'00'));
  shape([[11,29],[165,31],[11,31]],horizontal(11,154,tint+'f0',tint+'43',tint+'00'));
  // A small lens at the edge. It never enters a playable lane.
  rect(11,-33,4,66,gradient(11,-33,11,33,[[0,tint+'06'],[.35,hi],[.56,'#ffffff'],[1,tint+'26']]));
  shine([12,0],22,53,tint+'82');
  shine([12,0],right?36:65,1.6,hi+'8c');
  shape([[11,-12],[14,-1.4],[right?23:28,0],[14,1.4],[11,12]],'#f7ffffe6');
  g.restore();
  g.save();
  g.shadowColor='#08152cc9';g.shadowOffsetY=1;g.shadowBlur=3;
  if(isSkill) {
    const stamp='S'+(i+1)+' '+durations[i]+'s';
    const size=stamp.length>6?29:34;
    label(stamp,cx-88,lift,size,ink,596,'center',144);
  }else{
    const x=cx+44;
    g.shadowColor=iconColor+'aa';g.shadowBlur=7;g.shadowOffsetY=0;
    const orb=gradient(x-18,lift-20,x+14,lift+23,[[0,iconColor],[1,typeColor[m]]]);
    g.fillStyle=orb;
    g.beginPath();
    g.arc(x,lift,22,0,Math.PI*2);
    g.fill();g.shadowBlur=0;
    g.lineWidth=1.4;g.strokeStyle='#ffffff8f';g.stroke();
    g.drawImage(images[m],x-23,lift-23,46,46);
    g.shadowColor='#130c24ae';g.shadowBlur=4;g.shadowOffsetY=1;
    label(m,cx+72,lift,23,ink,582,'left');
  }
  g.restore();
}

function intervals(col,idx,images) {
  const {lo,hi,x,y}=col;
  function span(isSkill,a,b,i) {
    if(b<=lo||a>=hi)return;
    const start=Math.max(a,lo),stop=Math.min(b,hi),sy=y(start),ey=y(stop);
    const cx=isSkill?x:x+width, sign=isSkill?-1:1, accent=isSkill?leftAccent:rightAccent;
    const rail=cx+sign*7;
    const type=isSkill?'skill':'fever';
    audit.spans.push({col:idx,type,i,start,stop,sy,ey,rail});
    if(isSkill)rect(x,ey,width,sy-ey,horizontal(x,width,'#1d9aab70','#1d80962c','#1a80911f'));
    else {
      const grad=g.createLinearGradient(cx-105,0,cx,0);
      grad.addColorStop(0,'#d26cad00');grad.addColorStop(1,'#d26cad61');
      rect(cx-105,ey,105,sy-ey,grad);
    }
    const outer=rail+sign*4.5;
    const cap=(cy,tip)=>g.rect(Math.min(outer,tip),cy-2,Math.abs(tip-outer),4);
    g.beginPath();
    g.rect(rail-4.5,ey,9,sy-ey);
    if(stop===b)cap(ey,rail-sign*30);
    if(start===a)cap(sy,cx-sign*30);
    g.fillStyle=accent;g.fill();
    // A cut has two slashes on the margin. An actual endpoint closes on the lane.
    const join=(y,towards)=>{
      const tint=isSkill?'#a1f5f6':'#ffd0ec';
      const H=towards*34;
      rect(rail-2,Math.min(y,y+H),4,34,gradient(0,y,0,y+H,[[0,accent],[1,accent+'00']]));
      for(const d of [10,21]){
        const j=y+towards*d;
        line(rail-10,j+4,rail+10,j-4,base,8);
        line(rail-10,j+4,rail+10,j-4,tint,3.2);
      }
    };
    if(stop!==b)join(ey,-1);
    if(start!==a) {
      join(sy,1);
      if(isSkill)label('S'+(i+1),cx-75,sy+39,26,accent,580);
      else {
        const m=song.missions[i];
        g.beginPath();g.arc(cx+40,sy+39,16,0,2*Math.PI);g.fillStyle=typeColor[m];g.fill();
        g.drawImage(images[m],cx+22,sy+21,36,36);
        label(m,cx+65,sy+39,22,'#ecc4de',520,'left');
      }
      return;
    }
    let lift=sy-78;
    const occupied=col.group.filter(m=>m.t>=lo).map(m=>y(m.t));
    while(occupied.some(yy=>Math.abs(yy-lift)<58))lift-=18;
    if(sy-ey<108){
      const x1=cx+sign*17;
      // The leader stays between the clock and the true interval.
      g.save();g.beginPath();
      g.moveTo(cx+sign*13,lift+28);g.lineTo(x1,lift+34);
      g.lineTo(x1,sy-6);g.lineTo(cx+sign*11,sy);
      g.lineWidth=2;g.lineJoin='round';g.strokeStyle=isSkill?'#a5f4fa':'#ffceeb';g.stroke();
      g.beginPath();g.arc(cx+sign*11,sy,3.5,0,2*Math.PI);g.fillStyle=isSkill?'#daffff':'#fff2fb';g.fill();
      g.restore();
    }
    markerRibbon(isSkill,i,cx,lift,images);
  }
  events.skill.forEach((a,i)=>span(true,a,skillEnd(a,durations[i]),i));
  events.fever.forEach(([a,b],i)=>song.missions[i]&&span(false,a,b,i));
}
function segment(a,b,t) {
  const u=(t-a.t)/(b.t-a.t);
  const f=mode=>mode==='in'?u*u:mode==='out'?u*(2-u):u;
  const [left,right]=Array.isArray(a.ease)?a.ease:[a.ease,a.ease];
  const l=a.pos+(b.pos-a.pos)*f(left),r=a.pos+a.size+(b.pos+b.size-a.pos-a.size)*f(right);
  return sample.mirror?[24-r,24-l]:[l,r];
}
const foil=document.createElement('canvas');
const foilContext=foil.getContext('2d',{willReadFrequently:true});
function ribbon(left,right,guide) {
  if(!left.length)return;
  if(guide){
    g.beginPath();
    for(const p of left.concat([...right].reverse()))g.lineTo(...p);
    g.closePath();g.fillStyle=guide?'#ab9af13c':'#6094fc95';g.fill();
  }else{
    const x=Math.floor(Math.min(...left.map(p=>p[0]))),y=Math.floor(left.at(-1)[1]);
    const w=Math.ceil(Math.max(...right.map(p=>p[0])))-x,h=Math.ceil(left[0][1])-y;
    if(w>0&&h>0){
      foil.width=w;foil.height=h;
      const tile=foilContext.createImageData(w,h),rgb=tile.data;
      let j=1;
      for(let row=h-1;row>=0;row--){
        const cy=y+row+.5;
        if(cy>left[0][1]||cy<left.at(-1)[1])continue;
        while(j<left.length-1&&left[j][1]>cy)j++;
        const k=(left[j-1][1]-cy)/(left[j-1][1]-left[j][1]);
        const at=a=>a[j-1][0]+k*(a[j][0]-a[j-1][0])-x;
        const a=at(left),b=at(right);
        for(let p=Math.max(0,Math.floor(a));p<Math.min(w,Math.ceil(b));p++){
          const u=Math.max(0,Math.min(1,(p+.5-a)/(b-a)));
          const l=(1-u)**3,r=u**4,v=l+r,z=4*(w*row+p);
          rgb[z]=74+56*v;rgb[z+1]=118+103*l+35*r;rgb[z+2]=235+20*v;rgb[z+3]=152+70*v;
        }
      }
      foilContext.putImageData(tile,0,0);
      g.drawImage(foil,x,y);
    }
  }
  g.strokeStyle=guide?'#978ad5':'#b4deff';g.lineWidth=guide?2:2.5;
  g.lineJoin='round';
  for(const side of [left,right]){
    g.beginPath();for(const p of side)g.lineTo(...p);g.stroke();
  }
}
function drawRibbons(col,idx) {
  const {lo,hi,x,y}=col;
  for (const [chain,n] of song.notes.entries()) {
    if(!n.node)continue;
    const guide=n.type==='guide',seq=n.node.filter(numeric);
    const left=[],right=[];
    for(let j=1;j<seq.length;j++) {
      const a=seq[j-1],b=seq[j],u=Math.max(lo,a.t),v=Math.min(hi,b.t);
      if(v<=u)continue;
      for(let k=left.length?1:0;k<=40;k++) {
        const t=u+(v-u)*k/40;
        const [l,r]=segment(a,b,t);
        left.push([x+l*16,y(t)]);right.push([x+r*16,y(t)]);
      }
      audit.ties.push({col:idx,chain,j,u,v,start:segment(a,b,u),stop:segment(a,b,v),mid:segment(a,b,(u+v)/2)});
    }
    ribbon(left,right,guide);
    for(const [t,dy] of [[lo,1],[hi,-1]]) {
      if(t===end || t<=seq[0].t || t>seq.at(-1).t)continue;
      const j=seq.findIndex(n=>n.t>=t);
      const [l,r]=segment(seq[j-1],seq[j],t);
      const mx=x+(l+r)*8,ey=y(t);
      const start=x+l*16, spanW=(r-l)*16;
      const tint=guide?'#b8a4f2':'#72c6ff';
      g.save();
      g.beginPath();g.rect(x-2,Math.min(ey,ey+dy*46),width+4,46);g.clip();
      rect(start,Math.min(ey,ey+dy*30),spanW,30,gradient(0,ey,0,ey+dy*30,[[0,tint+'3d'],[1,tint+'00']]));
      rect(start,Math.min(ey,ey+dy*2),spanW,2,horizontal(start,spanW,tint+'88','#e4f9ff',tint+'88'));
      const radius=Math.min(spanW/3,15);
      for(const d of [12,23]){
        const ay=ey+dy*d;
        const paint=d===12?'#e1f9ff':tint;
        line(mx-radius,ay+5,mx+radius,ay-5,paint,3.8);
      }
      g.restore();
      audit.cuts.push({col:idx,t,chain,l,r});
    }
  }
}
function drawNotes(col,idx,atlas) {
  const {lo,hi,x,y}=col;
  const painted=new Set();
  for (const [chain,n] of song.notes.entries()) {
    if(n.type==='guide')continue;
    const seq=n.node || [n];
    for(const [j,p] of seq.entries()) {
      if(p.t<lo||p.t>hi||(p.t===hi&&hi!==end)||p.visible===false||!numeric(p))continue;
      let kind=p.type || 'tap';
      if(kind==='flick') {
        let dir=p.dir;
        if(sample.mirror)dir=({left:'right',right:'left'})[dir]??dir;
        if(dir==='left'||dir==='right')kind+='-'+dir;
      } else if(n.node && kind!=='trace') {
        kind=j===0?'slide-start':j===seq.length-1?'slide-end':'slide-node';
      }
      const [ax,ay,w,h]=SPRITES[kind+'-'+p.size];
      const dx=x+flipped(p)*16+(p.size*16-w)/2,dy=y(p.t)-42;
      const key=[kind,dx,dy,w].join('/');
      if(painted.has(key))continue;
      painted.add(key);
      g.drawImage(atlas,ax,ay,w,h,dx,dy,w,h);
      audit.notes.push({chain,j,col:idx,t:p.t,lane:flipped(p),size:p.size,kind,x:dx,y:dy,w,h});
    }
  }
}
async function render(){
  const images={};
  await Promise.all(['notes',song.id,...new Set(song.missions),...Object.keys(sideMedia)].map(async key=>{
    const pic=new Image();pic.src=sideMedia[key]??MEDIA[key];await pic.decode();images[key]=pic;
  }));
  await Promise.all(['激奏镜像技能每段秒',song.title,'12345','COMBO','Note BPM S #'].map(s=>document.fonts.load('700 30px '+face,s)));
  await document.fonts.ready;
  el('sheet').style.width=(itemWidth+sideWidth)/3+'px';

  const total = bottom + bottomGap;
  el('lanes').style.height = total / 3 + 'px';
  // One continuous coordinate system, with a small overscan around each screenshot.
  // Keeping a 36+ megapixel canvas and its compositor copies alive exceeds the worker budget.
  window.takiPaint = ({x, y, w, h}) => {
    const margin = 16;
    const left = Math.max(0, x - margin), top = Math.max(0, y - margin);
    const right = Math.min((itemWidth + sideWidth) / 3, x + w + margin);
    const endY = Math.min(total / 3, y + h + margin);
    if (endY <= top) return;
    const width = Math.round((right-left)*3), height = Math.round((endY-top)*3);
    canvas.width = width;
    canvas.height = height;
    Object.assign(canvas.style, {left:left+'px', top:top+'px', width:width/3+'px', height:height/3+'px'});
    for (const values of Object.values(audit)) if (Array.isArray(values)) values.length = 0;
    audit.head=[];audit.icons=[];audit.sideWidth=sideWidth;
    g.translate(-left*3, -top*3);
    rect(0,0,itemWidth+sideWidth,total,base);
    g.save();g.translate(sideWidth,0);
    for(const [i,col] of columns.entries()){
      // Snap only the frame edge. Interior notes keep the original tick scale.
      col.y=t=>t===col.hi?trackTop:bottom-(t-col.lo)*beat/480;
      if(i>0)rect(col.x-p0-1,34,2,bottom+16,'#363855');
      drawGrid(col,i);intervals(col,i,images);drawRibbons(col,i);drawNotes(col,i,images.notes);
    }
    g.restore();
    heading(images);
  };
  document.title=song.title+' '+song.difficulty;
}
window.takiReady=render().then(()=>{
  if(notice){
    const caption=document.createElement('div');
    caption.className='source-notice';
    caption.textContent=notice;
    el('sheet').append(caption);
  }
});
