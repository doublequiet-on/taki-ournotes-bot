const sheet=document.querySelector('#sheet');
const active=window.__TAKI__;
const {people,bands}=active;
function repeat(n,make){return Array.from({length:n},(_,i)=>make(i)).join('')}
function light(band){
 const arch='<path d="M0 -539 Q-214 -305 0 -99 Q214 -305 0 -539Z M0 -490 Q-163 -301 0 -131 Q163 -301 0 -490Z"/><circle cy="-382" r="49"/><path d="M0 -431V-332 M-47 -382H47 M0 -308L-26 -249L0 -189L26 -249Z"/>';
 const effects={
  1:'<path d="M-600 156L-358 -254L-269 -239L45 -508L512 -320L421 105L238 187L265 324L-358 -254M-600 156L-523 -335L45 -508L179 18L512 -320L602 101L265 324L-515 417Z" fill="#9ae6ff" fill-opacity=".055"/><path d="M-600 156L45 -508L-358 -254L-523 -335L-515 417L179 18L265 324L421 105L45 -508" stroke-width="3"/>'+[[-358,-254],[-269,-239],[45,-508],[512,-320],[421,105],[265,324],[-523,-335]].map(([x,y])=>`<circle cx="${x}" cy="${y}" r="7" fill="white"/>`).join(''),
  2:repeat(16,i=>`<g transform="rotate(${i*22.5})">${arch}</g>`)+[545,554,565,610].map(r=>`<circle r="${r}"/>`).join('')+repeat(48,i=>`<path transform="rotate(${i*7.5})" d="M0 -567Q-50 -588 0 -610Q50 -588 0 -567Z"/>`),
  3:repeat(4,i=>`<rect x="-405" y="-405" width="810" height="810" rx="136" transform="rotate(${20+i*11})" stroke-width="${i===1?18:4}" stroke-dasharray="${i===2?'18 20':'none'}"/>`),
  4:repeat(12,i=>`<path d="M0 -560 Q-356 -210 0 -60 Q356 -210 0 -560Z" transform="rotate(${i*30})"/>`),
  5:repeat(42,i=>`<path transform="rotate(${i*8.57})" d="M0 -580 L0 -${i%3?520:450}" stroke-width="${i%3?4:10}"/>`)+'<circle r="506"/><circle r="598" stroke-width="6"/>'
 };
 return `<svg class="motif" viewBox="-632 -632 1264 1264" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="${band===2?3:2}">${effects[band]}</svg>`;
}
function logo(n){return `<img class="logo" src="assets/logo-${n}.png" alt="${bands[n].name}">`}
function fact(label,val){return val?`<div class="fact"><dt class="label">${label}</dt><dd class="value">${val}</dd></div>`:''}
// 只指定自然停顿。内容仍从人物资料读取，原句变动后交给浏览器换行。
const stops={
 "1":["你愿意，"],
 "2":["不过，","努力，","重蹈覆辙"],
 "4":["我们能不能"],
 "5":["发誓。","的话，"],
 "6":["用歌就能"],
 "7":["从没觉得"],
 "8":["是吧？"],
 "9":["晚上好"],
 "10":["你愿意，","人生"],
 "11":["其实，","也是可以"],
 "12":["她的，"],
 "14":["我藤都子，","兼顾，"],
 "15":["的事情，","的心情"],
 "16":["什么，"],
 "18":["茉幌"],
 "19":["也是比小凪"],
 "20":["我呀，"],
 "21":["从今天起，","我们就是"],
 "22":["高兴的点"],
 "23":["软弱的","来说"],
 "24":["热烈的掌声"],
 "25":["我从来没","家人，"]
};
function phraseBreaks(person){
 const requested=stops[person.id]||[]
 let text=person.catchCopy
 for(const phrase of requested)text=text.replace(phrase,phrase+'\n')
 return text
}
function schoolFacts(raw){
 const text=raw.replace(/^(初中|高中)([1-3])年级・([A-Z])班\(\2-\3\)$/,'$1 $2-$3').replace('・',' ');
 const match=text.match(/^((?:高中|大学)\d+年级) (.+(?:系|学科))$/);
 if(match)return fact('年级',match[1])+fact('院系',match[2]);
 return fact('班级',text);
}
function profile(p){
 const b=p.band;
 const quote=phraseBreaks(p);
 return `<article data-id="${p.id}" class="team${b} right" style="--color:${p.color};--band:${bands[b].color}">
  <div class="cover">
   ${light(b)}
   <div class="beam"></div>
   <img class="solo" src="assets/sprite-${p.id}.png" alt="${p.name}">
   ${logo(b)}
   <div class="signature">
    <div class="identity"><h1 class="name${Array.from(p.name).length>4?' long':''}">${p.name}</h1>${p.stage?`<span class="alias" aria-label="艺名">${p.stage}</span>`:''}</div>
    <div class="english">${p.english}</div>
   </div>
   <div class="lineup">
    <div class="id"><span class="label">#</span><b class="value">${p.id}</b></div>
    <div class="band"><span class="value">${bands[b].name}</span></div>
    <div class="part"><span class="value">${p.part}</span></div>
    ${p.voiceActor?`<div class="voice"><span class="label">CV</span> <span class="value">${p.voiceActor}</span></div>`:''}
   </div>
   <blockquote>${quote}</blockquote>
  </div>
  <dl class="stats">${fact('生日',p.birth.month?p.birth.month+'月'+p.birth.day+'日':'')}${fact('星座',p.constellation)}${fact('身高',p.height)}</dl>
  <dl class="life">${fact('昵称',p.nickname)}${fact('学校',p.school)}${schoolFacts(p.schoolClass)}${fact('兴趣',p.hobby.replace('收集喜欢的东西（','收集喜欢的东西\n（'))}${fact('喜欢的食物',p.favoriteFood)}${fact('讨厌的食物',p.hatedFood)}</dl>
  <p>${p.description}</p>
 </article>`
}
sheet.className=active.view;
function heading(){
 return '<header><h1>'+(active.view==='candidates'?'角色候选':'角色')+'</h1><span class="count"><b>'+people.length+'</b> 人</span></header>';
}
// 原图坐标。纵向取发顶或帽冠，横向沿脸的视觉中线，举手、琴头和兜帽尖耳不计入身高。
const headAnchor={
 2:[761,145], 4:[760,144], 1:[762,150], 5:[762,145], 3:[799,147],
 10:[798,139], 8:[756,138], 6:[783,138], 9:[753,138], 7:[819,117],
 13:[772,114], 15:[754,117], 11:[773,115], 14:[776,108], 12:[807,118],
 18:[793,112], 19:[786,112], 16:[804,108], 20:[797,114], 17:[781,118],
 23:[753,114], 24:[763,122], 21:[764,126], 25:[776,124], 22:[800,124]
};
const teamWidth=[937,924,826,907,920];
function group(team){
 const b=team[0].band, size=teamWidth[b-1], scale=size/1536;
 const slot=Math.min(510,1380/team.length);
 return `<section class="ensemble team${b}" style="--color:${bands[b].color}">
  ${light(b)}${logo(b)}
  <div class="cast">${team.map(p=>{
    const [x,y]=headAnchor[p.id];
    const left=Math.round(slot/2+16-x*scale), top=Math.round(57-y*scale);
    return `<figure data-id="${p.id}" style="--color:${p.color};width:${slot}px">
     <span class="pane"><span class="art"><img class="portrait" src="assets/sprite-${p.id}.png" style="width:${size}px;left:${left}px;top:${top}px" alt="${p.name}"></span></span>
     <figcaption>
      <div class="name">${p.name}</div>
      <div class="details"><span class="part">${p.part}</span><span class="id"><small>#</small>${p.id}</span></div>
     </figcaption>
    </figure>`;
  }).join('')}</div>
 </section>`;
}
function shortlist(){
 return people.map(p=>`<div data-id="${p.id}" class="entry" style="--color:${p.color}">
  <div class="avatar"><img src="assets/face-${p.id}.png" alt="${p.name}"></div>
  <div class="name">${p.name}</div><div class="band">${logo(p.band)}</div>
  <div class="part">${p.part}</div><div class="id"><small>#</small>${p.id}</div>
 </div>`).join('');
}
const byId=new Map(people.map(person=>[person.id,person]));
sheet.innerHTML=active.view==='profile'?profile(people[0]):heading()+
 (['part','candidates'].includes(active.view)?shortlist():active.groups.map(ids=>group(ids.map(id=>byId.get(id)))).join(''));
for (const text of active.hints){
 const note=document.createElement('footer');
 note.textContent=text;
 sheet.appendChild(note);
}
