// An original paint layer for the pale-grid cover. Keep all marks in sheet
// coordinates so they continue through the folds and underneath the stat paper.
function drawCoverColour(sheet, width, height, scale, inks) {
  const paint = document.createElement("canvas");
  paint.width = Math.ceil(width * scale);
  paint.height = Math.ceil(height * scale);
  const ctx = paint.getContext("2d");
  ctx.scale(scale,scale);
  const crest = inks?.orange ?? "#ffd532";
  const portraitThrow = inks?.pink ?? "#fa694f";
  const soleSweep = inks?.cyan ?? "#3678ec";
  const soleShadow = inks?.violet ?? "#6559d3";
  const trailingInk = inks?.cyan ?? "#55cdd5";
  let seed = 429869;
  function random() {
    seed=(Math.imul(seed,1664525)+1013904223)>>>0;
    return seed/4294967296;
  }
  function shape(d,colour) {
    ctx.fillStyle=colour; ctx.fill(new Path2D(d));
  }

  // Each throw has a pooled centre and a few specified jets. The same jets
  // locate the trailing islands, instead of scattering dots across the page.
  function impact(x,y,radius,angle,stretch,colour,jets) {
    ctx.save(); ctx.translate(x,y); ctx.rotate(angle); ctx.scale(stretch,1);
    const blob = new Path2D();
    for (let i=0; i<=180; i++) {
      const a=2*Math.PI*i/180;
      let r=radius*(1+.13*Math.sin(3*a+.8)+.09*Math.sin(5*a+1.1)+.036*Math.sin(13*a));
      for (const [direction,length,spread] of jets) {
        const d=Math.atan2(Math.sin(a-direction),Math.cos(a-direction));
        r+=Math.min(radius*.48,length*.68)*Math.exp(-.5*(d/(spread+.12))**2);
      }
      const px=r*Math.cos(a), py=r*Math.sin(a);
      if (i===0) blob.moveTo(px,py); else blob.lineTo(px,py);
    }
    blob.closePath(); ctx.fillStyle=colour; ctx.fill(blob);
    for (const [direction, length, spread] of jets) {
      ctx.save(); ctx.rotate(direction);
      const root=radius*.58, end=radius+length;
      const neck=radius*(.12+spread), bend=(random()-.5)*length*.43;
      const cap=Math.max(.66,neck*(.28+random()*.41));
      // Surface tension leaves a rounded bead at the end of a curved neck.
      ctx.beginPath(); ctx.moveTo(root,-neck*1.5);
      ctx.bezierCurveTo(radius+length*.30,-neck*.78,end-length*.26,bend*.82,end-cap*2,bend-cap*.68);
      ctx.bezierCurveTo(end+cap*1.3,bend-cap*1.3,end+cap*1.12,bend+cap*1.52,end-cap*1.6,bend+cap*.87);
      ctx.bezierCurveTo(end-length*.31,bend*.65+neck*.24,radius+length*.19,neck*.36,root,neck*1.6);
      ctx.closePath(); ctx.fill();
      for (let i=0; i<15; i++) {
        const along=radius+length+(random()**1.35)*(length*.82+radius*.66);
        const across=bend+(random()-.5)*Math.max(10,along*spread*4.5);
        const size=.55+random()**3*Math.min(5.4,radius*.13);
        ctx.beginPath();
        ctx.ellipse(along,across,size*(1.25+random()*.7),size,random()*.55-.27,0,2*Math.PI);
        ctx.fill();
      }
      ctx.restore();
    }
    ctx.save(); ctx.clip(blob);
    ctx.globalCompositeOperation="destination-out";
    // Small uncoated spots in the dense part of a throw let the floor show.
    for (let i=0; i<radius*1.9; i++) {
      const px=(random()-.5)*2.8*radius, py=(random()-.5)*2.8*radius;
      const grain=.28+random()**5*radius*.10;
      ctx.globalAlpha=.25+random()*.70;
      ctx.beginPath(); ctx.ellipse(px,py,grain*1.3,grain,-.55,0,Math.PI*2); ctx.fill();
    }
    ctx.restore();
    ctx.restore();
  }

  // The first throw comes over the top edge and breaks again beside the title. Thin
  // filaments and small, separate islands connect the two impacts.
  const header=sheet.querySelector(".lyric-page header").getBoundingClientRect();
  const bounds=sheet.getBoundingClientRect();
  const headRight=header.right-bounds.left;
  ctx.save(); ctx.translate(headRight-24,0);
  shape("M -218 -7 C -167 3 -136 14 -83 14 C -46 15 -21 21 9 39 C -23 17 -33 10 -68 7 C -123 0 -156 -6 -170 -9 Z",crest);
  shape("M -121 -2 C -93 0 -67 3 -47 11 Q -76 5 -108 5 Z",inks?.orange ?? "#efac20");
  ctx.restore();
  impact(headRight-10,18,26,.40,1.24,crest,
    [[-.88,41,.11],[-.38,66,.052],[.30,22,.19],[1.12,32,.094],[2.22,21,.14],[3.08,55,.07]]);
  impact(headRight-10,104,8,-.22,1.14,inks?.orange ?? "#ffc72a",
    [[-1.28,18,.11],[-.19,12,.18],[1.35,14,.095],[2.7,11,.16]]);

  // A sideways throw passes under the portrait and stat slip. The pale
  // paper itself occludes the paint; its torn edge still has a physical edge.
  const art=sheet.querySelector(".portrait-frame").getBoundingClientRect();
  const seam=art.bottom-bounds.top+12;
  ctx.save(); ctx.translate(0,seam);
  shape("M -18 29 C 28 15 74 -8 135 -8 Q 162 -8 190 -21 C 161 -4 143 0 121 3 C 67 13 44 23 7 39 L -18 44 Z",portraitThrow);
  shape("M 90 9 C 142 -6 185 -6 226 -29 C 198 -8 135 4 104 11 Z",inks?.pink ?? "#ff9962");
  ctx.restore();
  impact(0,seam+13,19,-.37,1.26,inks?.pink ?? "#f36e54",[[.12,26,.12],[.9,15,.15],[1.79,31,.07],[2.55,17,.14],[-1.36,30,.08]]);
  impact(art.right-bounds.left+8,seam-8,9,-.50,1.25,portraitThrow,[[.08,20,.09],[-1.6,12,.15],[1.25,14,.13],[2.4,7,.19]]);

  // A second, lighter throw cuts across the empty part of the gacha heading.
  // A few drops skip the fold into the space between skill articles.
  const gacha=sheet.querySelector(".gachas dt").getBoundingClientRect();
  const midY=gacha.top-bounds.top+5;
  ctx.save(); ctx.translate(width,midY);
  shape("M 7 -13 C -24 -9 -48 -9 -68 -3 C -84 2 -115 5 -137 15 C -117 10 -92 7 -70 5 C -36 2 -14 -7 8 -6 Z",inks?.violet ?? "#ffbc70");
  ctx.restore();
  impact(width-73,midY,10,-.19,1.12,inks?.violet ?? "#ffa353",[[.10,21,.13],[1.95,11,.15],[2.98,29,.085],[-1.19,13,.10]]);
  const skillBreak=sheet.querySelector(".skills article:nth-child(2)").getBoundingClientRect();
  impact(skillBreak.right-bounds.left-4,skillBreak.top-bounds.top+6,5,.28,1.0,inks?.orange ?? "#ffbc4d",
    [[-.75,9,.12],[1.53,6,.15],[2.82,11,.10]]);

  // A wide, broken sweep of blue and violet crosses the bottom margin, with
  // the shoe knocking a real tread pattern out of both colours in the caller.
  ctx.save(); ctx.translate(0,height);
  shape("M -18 -140 C 8 -115 20 -112 24 -99 C 28 -82 44 -78 49 -82 C 55 -85 40 -104 49 -108 C 56 -111 68 -85 80 -81 C 93 -77 82 -107 90 -111 C 94 -112 98 -105 100 -101 C 106 -83 113 -82 130 -83 C 153 -85 143 -70 167 -68 C 191 -66 222 -72 258 -79 C 210 -56 174 -50 158 -44 C 153 -41 156 -38 170 -40 L 194 -45 C 160 -27 137 -33 113 -21 C 98 -14 99 -8 129 -11 C 146 -14 169 -17 202 -27 C 164 -6 129 4 116 12 L -18 12 Z",soleSweep);
  shape("M -12 -80 C 24 -50 42 -50 73 -65 C 62 -46 40 -41 50 -38 C 60 -36 84 -43 101 -47 C 89 -35 65 -25 72 -22 C 85 -20 117 -31 136 -33 C 111 -18 85 -14 92 -7 L 112 8 L -12 8 Z",soleShadow);
  shape("M 63 -5 C 112 -39 167 -39 234 -67 C 207 -50 167 -40 144 -29 C 133 -23 123 -18 123 -15 C 160 -26 194 -36 215 -39 C 166 -21 113 -5 94 7 Z",inks?.teal ?? "#55cdd5");
  ctx.restore();
  impact(45,height-71,22,-.52,1.16,soleSweep,[[2.7,40,.10],[-1.45,39,.070],[-.68,26,.10],[.14,42,.06],[1.18,16,.14]]);
  impact(151,height-52,8,-.4,1.16,inks?.teal ?? "#55cdd5",[[.12,23,.08],[-1.25,12,.16],[2.65,15,.16]]);

  // Dry skips in the dragged paint follow the same diagonal as the blue sweep.
  ctx.save(); ctx.translate(0,height); ctx.globalCompositeOperation="destination-out";
  for (let i=0; i<200; i++) {
    const x=random()*220, y=-14-x*.255 + (random()-.5)*33;
    ctx.fillStyle="#000"; ctx.globalAlpha=.22+random()*.68;
    ctx.beginPath(); ctx.ellipse(x,y,.6+random()**3*5.4,.35+random()*.7,-.35,0,2*Math.PI); ctx.fill();
  }
  ctx.restore();

  // Carry paint into the open ground beneath the gacha clipping. This swing
  // passes behind the green band mark and comes out along the centre fold.
  const pool=sheet.querySelector(".gachas dd:last-child").getBoundingClientRect();
  const gap=Math.max(0,bounds.bottom-pool.bottom-10);
  ctx.save(); ctx.translate(width,height); ctx.scale(1,Math.min(1,gap/240));
  shape("M 15 -221 C -28 -208 -55 -188 -96 -173 C -143 -153 -180 -159 -217 -139 C -171 -153 -142 -146 -106 -154 C -140 -138 -173 -134 -202 -117 C -171 -128 -149 -127 -129 -133 C -94 -143 -71 -160 -37 -162 C -18 -163 -4 -159 14 -167 Z",trailingInk);
  impact(-8,-200,23,2.77,1.28,trailingInk,[[-1.9,24,.13],[-.5,31,.10],[.07,57,.07],[.82,28,.12],[2.67,20,.16]]);
  impact(-181,-139,9,-.48,1.1,inks?.pink ?? "#f37b67",[[.2,16,.10],[2.86,19,.11],[-1.45,10,.16],[1.36,8,.14]]);
  ctx.restore();

  resistCoverText(sheet, paint, scale);
  return paint;
}

// Draw the editable MV contours on the same stock and with the same ink tooth.
async function drawMvColour(sheet, width, height, scale, placement, cutHand = true) {
  const diagonal = placement === "diagonal";
  const shapes = new Image();
  shapes.src = "/member-detail/type-study/mv-shapes.svg#" + placement;
  await shapes.decode();
  const paint = document.createElement("canvas");
  paint.width = Math.ceil(width * scale);
  paint.height = Math.ceil(height * scale);
  const ctx = paint.getContext("2d");
  ctx.scale(paint.width / 823, paint.height / 877.21875);
  ctx.drawImage(shapes, 0, 0, 823, 877.21875);
  // Register the official hand stencil to the fullest part of the violet flick.
  if (cutHand) {
    const hand = new Image();
    const stencil = sheet.style.getPropertyValue("--peace-cut").trim();
    hand.src = stencil.slice(4,-1).replace(/^["']|["']$/g,"");
    await hand.decode();
    ctx.save();
    if (diagonal) {
      ctx.translate(669,722);
      ctx.scale(1.55,1.55);
    } else {
      ctx.translate(742,805);
    }
    ctx.rotate(-.23);
    ctx.globalCompositeOperation = "destination-out";
    ctx.drawImage(hand,-19,-19,38,38);
    ctx.restore();
  }
  resistCoverText(sheet, paint, scale, diagonal);
  return paint;
}

function resistCoverText(sheet, paint, scale, diagonal = false) {
  const ctx = paint.getContext("2d");
  const bounds = sheet.getBoundingClientRect();
  // Leave legible white stock under the lettering. Use individual line boxes
  // as the resist, so a splash may still enter a gutter or the unused portion
  // of a short line. Feathering is in output pixels at the runtime pixel ratio.
  const resist=document.createElement("canvas");
  resist.width=paint.width; resist.height=paint.height;
  const mask=resist.getContext("2d"); mask.scale(scale,scale);
  if (sheet.hasAttribute("data-rehearsal-notes")) {
    // Lift pigment close to the actual contours. The gaps between stands and
    // guitar necks keep their colour; the text retains its own wider feather.
    const lineup = sheet.querySelector(".ikka-lineup");
    const box = lineup.getBoundingClientRect();
    ctx.save();
    ctx.setTransform(scale,0,0,scale,0,0);
    ctx.globalCompositeOperation = "destination-out";
    ctx.globalAlpha = .72;
    ctx.filter = "blur("+scale*2.8+"px)";
    for (const [dx,dy] of [[0,0],[-2.4,-1.6],[2.4,-1.6],[-2.4,1.6],[2.4,1.6]]) {
      ctx.drawImage(lineup, box.x-bounds.x+dx, box.y-bounds.y+dy, box.width, box.height);
    }
    ctx.restore();
  }
  if (diagonal) {
    // Keep the five levels on a common field when a broad stroke crosses a row.
    mask.fillStyle = "rgba(0,0,0,.48)";
    for (const row of sheet.querySelectorAll(".sequence, .bonus-table")) {
      const r = row.getBoundingClientRect();
      mask.fillRect(r.x-bounds.x-4, r.y-bounds.y-2, r.width+8, r.height+4);
    }
    mask.fillStyle = "#000";
  }
  const walker=document.createTreeWalker(sheet.querySelector("main"),NodeFilter.SHOW_TEXT);
  const range=new Range();
  const headerMask=document.createElement("canvas");
  headerMask.width=paint.width; headerMask.height=paint.height;
  const hmask=headerMask.getContext("2d"); hmask.scale(scale,scale);
  hmask.fillStyle="#000";
  for (let node; (node=walker.nextNode());) {
    if (!node.textContent.trim() || node.parentElement.closest(".art-page")) continue;
    const inHeader = Boolean(node.parentElement.closest(".lyric-page header"));
    range.selectNodeContents(node);
    for (const r of range.getClientRects()) {
      if (inHeader) {
        hmask.fillRect(r.x-bounds.x-11,r.y-bounds.y-6,r.width+22,r.height+12);
      } else {
        mask.fillRect(r.x-bounds.x-4,r.y-bounds.y-2.5,r.width+8,r.height+5);
      }
    }
  }
  ctx.save(); ctx.setTransform(1,0,0,1,0,0);
  ctx.globalCompositeOperation="destination-out";
  ctx.filter="blur("+scale*(diagonal ? 6 : 3.5)+"px)";
  ctx.globalAlpha=diagonal ? .84 : .96;
  ctx.drawImage(resist,0,0);
  ctx.filter="blur("+scale*8+"px)";
  ctx.globalAlpha=.96;
  ctx.drawImage(headerMask,0,0);
  ctx.restore();
}
