// The physical tooth of uncoated stock is common to splashes, screen dots
// and transferred paint. Store lost coverage and chipped lips in a small
// repeat; sample in CSS pixels, independent of the size of the mark or canvas.
const inkTooth = (() => {
  const period = 157;
  const resolution = 3;
  const size = period*resolution;
  const tile = document.createElement("canvas");
  tile.width = tile.height = size;
  const ctx = tile.getContext("2d");
  ctx.scale(resolution,resolution);
  let seed = 51069;
  function random() {
    seed = (Math.imul(seed,1664525)+1013904223) >>> 0;
    return seed/4294967296;
  }
  // Print wrapped ellipses so there is no straight seam where a tile repeats.
  function pore(x,y,rx,ry,angle,opacity) {
    ctx.globalAlpha=opacity;
    for (let px=x; px<period+rx; px+=period) {
      for (let py=y; py<period+rx; py+=period) {
        ctx.beginPath(); ctx.ellipse(px,py,rx,ry,angle,0,2*Math.PI); ctx.fill();
      }
    }
  }
  function scatter(count, radius, stretch, opacity) {
    for (let i=0;i<count;i++) {
      const rx=radius*(.35+.65*random()**2);
      const x=random()*period, y=random()*period;
      pore(x+rx>period ? x-period : x,y+rx>period ? y-period : y,
        rx,rx*stretch,-.63+(random()-.5)*.9,opacity*(.4+.6*random()));
    }
  }
  scatter(390,4.5,.56,.16);
  scatter(1300,1.55,.53,.72);
  scatter(600,.7,.81,.91);
  const data=ctx.getImageData(0,0,size,size).data;
  const coverage=new Uint8Array(size*size);
  const tooth=new Uint8Array(size*size);
  for (let y=0;y<size;y++) {
    for (let x=0;x<size;x++) {
      const i=y*size+x;
      const paper=data[i*4+3]/255;
      const roll=Math.sin(2*Math.PI*(x+2*y)/size + .9*Math.sin(6*Math.PI*y/size));
      coverage[i]=Math.round(250-8*(.5+.5*roll)-12*random()-207*paper);
      tooth[i]=Math.round(Math.min(1,paper*2.8+random()*.16)*255);
    }
  }
  return {size,resolution,coverage,tooth};
})();

function finishMattePaint(ctx, pixelsPerCss, offsetX=0, offsetY=0) {
  const {width,height}=ctx.canvas;
  const img=ctx.getImageData(0,0,width,height);
  const rgba=img.data;
  const alpha=new Uint8Array(width*height);
  for (let i=0;i<alpha.length;i++) alpha[i]=rgba[i*4+3];
  const {size,resolution,coverage,tooth}=inkTooth;
  const sample=resolution/pixelsPerCss;
  const wrap=n=>((Math.floor(n)%size)+size)%size;
  const xMap=Array.from({length:width},(_,x)=>wrap(x*sample+offsetX*resolution));
  const reach=Math.max(1,Math.round(pixelsPerCss*.9));
  const shoulder=Math.max(reach+1,Math.round(pixelsPerCss*3.5));
  for (let y=0;y<height;y++) {
    const patternY=wrap(y*sample+offsetY*resolution)*size;
    for (let x=0;x<width;x++) {
      const i=y*width+x;
      if (!alpha[i]) continue;
      const t=patternY+xMap[x];
      // Use the unmodified alpha when finding a lip. Holes already present in
      // the mask stay open, and thinning never invents new ink in blank areas.
      let edge=alpha[i];
      if (x>=reach) edge=Math.min(edge,alpha[i-reach]);
      if (y>=reach) edge=Math.min(edge,alpha[i-reach*width]);
      if (x+reach<width) edge=Math.min(edge,alpha[i+reach]);
      if (y+reach<height) edge=Math.min(edge,alpha[i+reach*width]);
      let body=edge;
      if (x>=shoulder) body=Math.min(body,alpha[i-shoulder]);
      if (y+shoulder<height) body=Math.min(body,alpha[i+shoulder*width]);
      const dryFraction=1-.45*body/255;
      const deposit=1-dryFraction*(1-coverage[t]/255);
      rgba[i*4+3]=(alpha[i]-.78*(alpha[i]-edge)*tooth[t]/255)*deposit;
    }
  }
  ctx.putImageData(img,0,0);
}

function drawMatteUnderline(parent,left,top,width,colour) {
  const canvas=document.createElement("canvas");
  const scale=devicePixelRatio, height=13;
  canvas.width=Math.ceil(width*scale); canvas.height=Math.ceil(height*scale);
  canvas.className="paint-pass"; canvas.setAttribute("aria-hidden","true");
  Object.assign(canvas.style,{left:left+"px",top:top+"px",width:width+"px",height:height+"px"});
  parent.prepend(canvas);
  const ctx=canvas.getContext("2d");
  ctx.scale(scale,scale); ctx.fillStyle=colour;
  ctx.beginPath(); ctx.moveTo(1,7);
  ctx.bezierCurveTo(width*.14,4,width*.42,5,width*.96,2);
  ctx.lineTo(width*.80,4); ctx.lineTo(width,3.8);
  ctx.bezierCurveTo(width*.74,6.2,width*.36,9,width*.04,10.1);
  ctx.quadraticCurveTo(-.6,10,1,7); ctx.fill();
  const sheet=parent.closest(".wall-study").getBoundingClientRect();
  const bounds=canvas.getBoundingClientRect();
  finishMattePaint(ctx,scale,bounds.left-sheet.left,bounds.top-sheet.top);
}
