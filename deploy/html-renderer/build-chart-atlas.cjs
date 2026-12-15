// Offline preparation only. Pins and upstream license details are in THIRD_PARTY.md.
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const { createHash } = require('node:crypto')
const { stripTypeScriptTypes } = require('node:module')
const { chromium } = require('playwright-core')

const [, , root, dest] = process.argv
if (!root || !dest || !process.env.BROWSER_PATH) {
  throw new Error('Set BROWSER_PATH and pass the source directory and a new output directory')
}
const pins = {
  "cassiopeia-ui-vue/src/vue/chartCanvasSkin.ts": "e0eae1b448581f5c792d715ec6e9f3955ffe2e3cd55dbc448e1320157b5f28b2",
  "cassiopeia-renderer-three/src/render/noteSkinLayout.ts": "6e527412e518228a3cee480917c054cd42e6c4a75cc97c1a77230c9bc343e5fd",
  "cassiopeia-plugin-our-notes/src/assets/manifest.ts": "982e408bf292a010596fe29d05623cdf53e8cf6110f9000dd970b031f0cd31f0",
  "cassiopeia-plugin-our-notes/src/assets/noteAtlas.ts": "e635465d5ed7fc6ce24519df7e7e2f2c772c041d72780f3115d145a0985442ef",
  "cassiopeia-plugin-our-notes/src/assets/note-skins/skin001.json": "65a5905864c36b60de6508110b5b22e944f8b81f5d87e38ecf2787e9785fb4f6",
  "cassiopeia-plugin-our-notes/src/assets/note-skins/skin001.png": "340e4af0bff294346d1603a73384eb9b916139e3d941c2d5f76bd1c23ef9e434"
}
function read(file) {
  const name = path.relative(root, file).split(path.sep).join('/')
  const content = name.endsWith('.png') ? fs.readFileSync(file) : fs.readFileSync(file, 'utf8').replaceAll('\r\n','\n')
  if (createHash('sha256').update(content).digest('hex') !== pins[name]) {
    throw new Error('Unexpected upstream version: ' + name)
  }
  return content
}
const ui = root + '/cassiopeia-ui-vue/src/vue'
const plugin = root + '/cassiopeia-plugin-our-notes/src'
const three = root + '/cassiopeia-renderer-three/src/render'
const cv=read(ui+'/chartCanvasSkin.ts'),layout=read(three+'/noteSkinLayout.ts'),meta=read(plugin+'/assets/manifest.ts')
function between(txt,left,right) {
 const i=txt.indexOf(left),j=right?txt.indexOf(right,i+1):txt.length
 if(i<0||j<0)throw Error([left,right])
 return txt.slice(i,j).trim()
}
function asJs(txt) {
 return stripTypeScriptTypes(txt.replaceAll('export ','').replaceAll('private ','')).replace(/ +$/gm,'').replace(/ {2,}(?=[,):;=])/g,'').replace(/(?<=[(,\w]) {2,}/g,' ').replace(/\n{3,}/g,'\n\n').trim()
}

const atlasRoot=plugin+'/assets/note-skins/skin001'
const source=JSON.parse(read(atlasRoot+'.json'))
const tex='data:image/png;base64,'+read(atlasRoot+'.png').toString('base64')
const skinJS=asJs([
  'const EMPTY_SPRITE_BOUNDS={width:0,height:0,centerX:0,centerY:0};',
  'const OUR_NOTES_LIVE_GEOMETRY={'+meta.match(/screenJudgementWidth: [\d.]+,/)[0]+'};',
  between(read(plugin+'/assets/noteAtlas.ts'),'export function sampleNoteSkinCurve','export interface NoteSkinDefinition'),
  between(layout,'const CENTER_LANE'),
  between(cv,'function sourceImageSize','export class ChartCanvasSkin'),
  'class ChartCanvasSkin { constructor(atlas){this.atlas=atlas;this.spriteCache=new Map();this.noteSkin="skin001"}',
  between(cv,'drawFlatNote(context:','export function loadChartCanvasSkin')
].join('\n'))
const scale=1.1,dpr=2
async function main(){
 const browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_PATH,args:['--disable-background-networking','--no-first-run','--disable-sync','--disable-extensions','--host-resolver-rules=MAP * ~NOTFOUND']})
 try{
  const page=await browser.newPage()
  await page.route('**/*',r=>r.abort())
  await page.addScriptTag({content:skinJS})
  const {png,sprites,metrics}=await page.evaluate(async({source,tex,scale,dpr})=>{
   window.OUR_NOTES_BUNDLED_NOTE_ATLASES={skin001:source}
   const image=new Image();image.src=tex;await image.decode()
   const data=new Map(source.atlas.data.m_RenderDataMap.map(([k,v])=>[JSON.stringify(k),v]))
   const atlas={image,region(name){
    const s=source.sprites[name].data,r=data.get(JSON.stringify(s.m_RenderDataKey)),b=s.m_Border
    return {rect:r.textureRect,offset:r.textureRectOffset,packingRotation:r.settingsRaw>>2&15,
      sourceSize:s.m_Rect,pivot:s.m_Pivot,pixelsToUnits:s.m_PixelsToUnits,mesh:s.originalRenderData?.mesh,
      border:{left:b.x,bottom:b.y,right:b.z,top:b.w}}
   }}
   const skin=new ChartCanvasSkin(atlas)
   const all=document.createElement('canvas'),one=document.createElement('canvas')
   all.width=4096;all.height=4096
   const painter=all.getContext('2d')
   const sprites={},metrics={}
   let x=0,y=0,row=0
   for(const kind of Object.keys(source.notes).sort()){
    metrics[kind]=skin.flatNoteBodyHeight(kind,384,scale)
    for(let size=1;size<=24;++size){
     const W=Math.ceil(size*16*scale/2)+100,H=120
     one.width=W*dpr*2;one.height=H*dpr*2
     const ctx=one.getContext('2d',{willReadFrequently:true});ctx.scale(dpr,dpr)
     const ok=skin.drawFlatNote(ctx,{kind,direction:kind==='flick'?'up':kind==='flick-left'?'left':kind==='flick-right'?'right':'none',
      centerX:W,centerY:H,width:size*16*scale,laneSpan:size,stageWidth:384,scale})
     if(!ok)throw Error(kind)
     const {data}=ctx.getImageData(0,0,one.width,one.height)
     let l=one.width,u=one.height,r=-1,b=-1
     for(let i=3;i<data.length;i+=4)if(data[i]){
      const x=(i>>2)%one.width,y=Math.floor((i>>2)/one.width)
      l=Math.min(l,x);r=Math.max(r,x);b=Math.max(b,y);u=Math.min(u,y)
     }
     if(r<0||l<=0||r>=one.width-1||u<=0||b>=one.height-1)throw Error('cropped '+kind+' '+size)
     const w=r-l+1,h=b-u+1
     if(x+w+4>all.width){x=0;y+=row;row=0}
     if(y+h+4>all.height)throw Error('overflow')
     painter.drawImage(one,l,u,w,h,x,y,w,h)
     sprites[kind+'-'+size]=[x,y,w,h,l-W*dpr,u-H*dpr]
     x+=w+4;row=Math.max(row,h+4)
    }
   }
   one.width=all.width;one.height=y+row;one.getContext('2d').drawImage(all,0,0)
   return {sprites,metrics,png:one.toDataURL().split(',')[1]}
  },{source,tex,scale,dpr})
  fs.mkdirSync(dest)
  fs.mkdirSync(path.join(dest,'chart'))
  const bytes=Buffer.from(png,'base64')
  fs.writeFileSync(path.join(dest,'chart','notes.png'),bytes)
  fs.writeFileSync(path.join(dest,'sprites.js'),'// Skin 1 at 110%, baked with Cassiopeia drawFlatNote. Source rectangle and offset from the judgment center.\nconst ATLAS_DPR='+dpr+';\nconst SPRITES={\n'+Object.entries(sprites).map(([name,row])=>'  "'+name+'":'+JSON.stringify(row)).join(',\n')+'\n};\n')
  console.log(Object.keys(sprites).length, 'sprites', createHash('sha256').update(bytes).digest('hex'))
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e.message);process.exitCode=1})
