// Original marks inspired by the pale, paint-spattered ground of
// アイライク・ユアライク. Coordinates are CSS pixels, sampled by Chromium at 3×.
async function drawCoverFloor(cardId, inks, mvShapes, entryway = false, hand = true) {
  const sheet = document.querySelector(".wall-study");
  const press = sheet.dataset.edition === "press";
  const coverPaint = sheet.dataset.accent === "cover-paint";
  const statSlip = sheet.hasAttribute("data-stat-slip");
  const matte = sheet.hasAttribute("data-matte-paint");
  const orange = coverPaint || ["orange","ink-splash"].includes(sheet.dataset.accent);
  const {width, height} = sheet.getBoundingClientRect();
  const scale = devicePixelRatio;
  const bareHallway = entryway === "hallway-bare" || entryway === "hallway-ink-edge";
  const foyer = entryway ? await loadEntryway(sheet, entryway) : null;
  const canvas = document.createElement("canvas");
  canvas.dataset.material = "painted-floor";
  canvas.setAttribute("aria-hidden", "true");
  canvas.width = Math.ceil(width * scale);
  canvas.height = Math.ceil(height * scale);
  sheet.insertBefore(canvas, sheet.querySelector("main"));
  const ctx = canvas.getContext("2d");
  ctx.scale(scale,scale);
  let seed = 692026;
  function random() {
    seed = (Math.imul(seed,1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  }

  // A grazing diagonal, wide spacing, and a pale double edge read as tile
  // joints at thumbnail size, without running parallel to lines of text.
  ctx.fillStyle = press ? "#fafaf6" : "#f8f6f0";
  ctx.fillRect(0,0,width,height);
  ctx.save();
  ctx.translate(width*.51,height*.49);
  ctx.rotate(-.16);
  const cell = press ? 91 : 79;
  for (let row=-9; row<=9; row++) {
    for (let col=-8; col<=8; col++) {
      const x = col*cell, y = row*cell;
      ctx.fillStyle = "rgba(148,133,106," + (random()*.032).toFixed(3) + ")";
      ctx.fillRect(x,y,cell,cell);
      ctx.strokeStyle = press ? "#e7e9e1" : "#e5e2d9";
      ctx.lineWidth = 1;
      ctx.strokeRect(x,y,cell,cell);
      ctx.strokeStyle = "#fffdf8";
      ctx.lineWidth = .8;
      ctx.beginPath(); ctx.moveTo(x+1,y+cell); ctx.lineTo(x+1,y+1); ctx.lineTo(x+cell,y+1); ctx.stroke();
    }
  }
  ctx.restore();
  const sheen = ctx.createRadialGradient(width*.52,height*.29,12,width*.52,height*.29,width*.75);
  sheen.addColorStop(0,"#fffffc88"); sheen.addColorStop(1,"#fffffc00");
  ctx.fillStyle = sheen; ctx.fillRect(0,0,width,height);

  async function printGroundLayers(mark) {
    if (coverPaint) {
      const paint = mvShapes ? await drawMvColour(sheet, width, height, scale, mvShapes, hand)
        : drawCoverColour(sheet, width, height, scale, inks);
      const pigment = paint.getContext("2d");
      if (sheet.hasAttribute("data-spray-proofs") && !sheet.hasAttribute("data-label-ground")) {
        cutCardNumber(pigment, height, cardId);
      }
      if (mark) {
        pigment.save(); pigment.setTransform(ctx.getTransform());
        pigment.globalCompositeOperation="destination-out";
        pigment.drawImage(mark,-56,-110,122,235); pigment.restore();
      }
      if (foyer) {
        pigment.save();
        pigment.setTransform(scale,0,0,scale,0,0);
        pigment.globalCompositeOperation="destination-out";
        pigment.drawImage(foyer.reserve,foyer.x,foyer.y,foyer.width,foyer.height);
        pigment.restore();
      }
      if (matte) finishMattePaint(pigment,scale);
      ctx.save(); ctx.setTransform(1,0,0,1,0,0);
      ctx.globalAlpha = .86;
      ctx.filter = "saturate(.86)";
      ctx.drawImage(paint,0,0); ctx.restore();
    }
    if (foyer) {
      ctx.save();
      ctx.setTransform(scale,0,0,scale,0,0);
      ctx.drawImage(foyer.ink,foyer.x,foyer.y,foyer.width,foyer.height);
      ctx.restore();
    }
  }
  if (bareHallway) {
    await printGroundLayers();
    return;
  }

  // The toe lands inside the empty left footer. The heel runs off the sheet.
  // Large herringbone lugs, an off-centre pivot and the hollow arch are cut
  // from the same contact patch so it reads as a single worn shoe impression.
  const sole = new Path2D("M -35 23 C -39 0 -30 -35 -18 -64 C -8 -92 18 -108 34 -99 C 54 -88 56 -56 49 -31 C 43 -9 30 8 22 31 C 17 46 22 65 18 87 C 15 109 -1 120 -18 116 C -34 112 -42 96 -40 75 C -38 52 -30 43 -35 23 Z");
  const mark = document.createElement("canvas");
  mark.width = 122*scale; mark.height = 235*scale;
  const stamp = mark.getContext("2d");
  stamp.scale(scale,scale); stamp.translate(56,110);
  stamp.save(); stamp.clip(sole);
  stamp.strokeStyle = "#788878";
  stamp.lineWidth = 6.8;
  for (let i=-142; i<145; i+=12.2) {
    stamp.beginPath(); stamp.moveTo(-50,i); stamp.lineTo(-8,i+18);
    stamp.lineTo(10,i+10); stamp.lineTo(54,i+26); stamp.stroke();
  }
  stamp.globalCompositeOperation="destination-out";
  stamp.strokeStyle = "#000"; stamp.fillStyle = "#000";
  stamp.lineWidth = 2.8;
  stamp.beginPath(); stamp.moveTo(-19,-103); stamp.bezierCurveTo(-32,-36,10,7,-24,112); stamp.stroke();
  stamp.beginPath(); stamp.ellipse(19,-63,24,23,0,0,Math.PI*2); stamp.fill();
  stamp.beginPath(); stamp.ellipse(27,34,21,29,.32,0,Math.PI*2); stamp.fill();
  stamp.globalCompositeOperation="source-over";
  stamp.strokeStyle="#788878";
  for (const radius of [5,12,19,24]) {
    stamp.lineWidth = radius===24 ? 2.4 : 3.3;
    stamp.beginPath(); stamp.arc(19,-63,radius,.2,Math.PI*2-.14); stamp.stroke();
  }
  stamp.lineWidth=2.2; stamp.stroke(sole); stamp.restore();
  const contact = stamp.getImageData(0,0,mark.width,mark.height);
  for (let y=0; y<mark.height; y++) {
    for (let x=0; x<mark.width; x++) {
      const i = (y*mark.width+x)*4+3;
      if (!contact.data[i]) continue;
      const wear = Math.sin(x/(scale*8)+Math.sin(y/(scale*17))) * .11
        + Math.sin((x+y*.51)/(scale*3.8))*.075;
      const dryContact = random()<.18 ? 0 : (.66+wear)*(.46+random()*.54);
      contact.data[i] *= matte ? .55+wear : dryContact;
    }
  }
  stamp.putImageData(contact,0,0);
  stamp.globalCompositeOperation="destination-out";
  for (let i=0; i<64; i++) {
    stamp.globalAlpha=.2+random()*.54;
    stamp.beginPath();
    stamp.ellipse(-39+random()*94,-100+random()*213,1+random()**2*6,.6+random()*2.4,-.45,0,Math.PI*2);
    stamp.fill();
  }
  ctx.save();
  if (foyer) {
    // At the trim line only the forefoot is visible, pointing back to the door.
    const {downHall} = foyer;
    ctx.translate(foyer.x + foyer.width*(downHall ? .34 : .43), height+(downHall ? 13 : 9));
    ctx.rotate(downHall ? -.27 : -.55);
    const soleScale = (downHall ? .44 : .76)*foyer.width/240;
    ctx.scale(soleScale, soleScale);
  } else if (statSlip) {
    const bounds = sheet.getBoundingClientRect();
    const total = sheet.querySelector(".growth-total").getBoundingClientRect();
    const hem = parseFloat(getComputedStyle(sheet).getPropertyValue("--slip-hem"));
    const left = sheet.querySelector(".art-page").getBoundingClientRect().left - bounds.left;
    // Register the very tip of the sole to the missing corner. Two or three
    // lugs land on the paper, and the rest of the print runs into the blue ink.
    // Keep the toe below the printed total when the bottom margin is trimmed.
    ctx.translate(left+70,total.bottom-bounds.top+Math.max(13,hem-27));
    ctx.rotate(.35); ctx.scale(1.35,1.35); ctx.translate(-28,100);
  } else {
    ctx.translate(press ? 31 : 41,height-(press ? 26 : 42)); ctx.rotate(press ? .65 : .37);
    const printSize = press ? 1.42 : 1.13;
    ctx.scale(printSize,printSize);
  }
  await printGroundLayers(mark);
  let tread;
  if (statSlip) {
    stamp.globalAlpha=1;
    stamp.globalCompositeOperation="source-in";
    const blue = stamp.createLinearGradient(-31,-25,34,-101);
    blue.addColorStop(0, foyer ? inks.violet : inks ? inks.violet+"9c" : matte ? "#6559d39c" : "#5140ba70");
    blue.addColorStop(.5, inks?.violet ?? (matte ? "#6559d3" : "#3f40b9"));
    blue.addColorStop(1, inks?.violet ?? (matte ? "#4b55cc" : "#493bd8"));
    stamp.fillStyle=blue;
    stamp.fillRect(-56,-110,122,235);
    if (matte) {
      const placement = ctx.getTransform();
      finishMattePaint(stamp,scale*scale/Math.hypot(placement.a,placement.b),11,97);
    }
    // Hand the same physical impression and its CSS-pixel placement to the paper.
    tread = {mark, matrix:new DOMMatrix().scale(1/scale).multiply(ctx.getTransform())};
  }
  ctx.globalAlpha=statSlip ? .9 : press ? .40 : .49;
  ctx.drawImage(mark,-56,-110,122,235);
  if (orange && !statSlip) {
    // Pigment transfers onto a few raised lugs; the missing contact and pores
    // come from the already worn impression, including its off-centre pivot.
    stamp.globalAlpha=1;
    stamp.globalCompositeOperation="source-in";
    const transfer=stamp.createLinearGradient(-21,-40,6,-78);
    transfer.addColorStop(0,"#e4673200");
    transfer.addColorStop(.26,"#e4673220");
    transfer.addColorStop(.42,"#e46732e0");
    transfer.addColorStop(.76,"#f48646");
    transfer.addColorStop(1,"#e4673200");
    stamp.fillStyle=transfer;
    stamp.fillRect(-56,-110,122,235);
    ctx.globalAlpha=.85;
    ctx.drawImage(mark,-56,-110,122,235);
  }
  ctx.restore();

  if (coverPaint || sheet.dataset.accent === "ink-splash") return tread;
  // One dry brush entering from the top right. Individual bristles distribute
  // the pigment along the swipe; only a few thrown droplets reach inwards.
  const green = getComputedStyle(sheet).getPropertyValue("--logo-green").trim();
  if (press) {
    // A brush dragged around a turn: darker at the outside under pressure,
    // then splaying into separate hairs as the hand lifts off the page.
    ctx.save(); ctx.translate(width,height);
    for (let hair=0; hair<88; hair++) {
      const offset=(random()-.5)*13, lift=random();
      ctx.strokeStyle = hair%7===0 ? "#098368" : green;
      ctx.lineWidth=.35+random()*.9; ctx.globalAlpha=.24+random()*.61;
      ctx.beginPath(); ctx.moveTo(17,-128+offset);
      ctx.bezierCurveTo(-29,-123+offset,-124-offset,-67,-131-offset,-39);
      ctx.bezierCurveTo(-138-offset,-14+offset,-88,-33+offset,-57,-59+offset*.2);
      if (lift>.16) {
        ctx.bezierCurveTo(-31,-81+offset,-11,-102+offset,-17,-100+offset*.45);
        ctx.bezierCurveTo(-37,-101+offset,-99+offset, -34,-104-lift*21, 8+offset);
      }
      ctx.stroke();
    }
    ctx.globalAlpha=.57;
    for (let i=0; i<41; i++) {
      const x=-137+random()*50, y=-51+random()*60;
      ctx.fillStyle=green; ctx.beginPath();
      ctx.ellipse(x,y,.4+random()**3*2.4,.3+random()**3*1.7,-.6,0,Math.PI*2); ctx.fill();
    }
    ctx.restore();
    if (orange) drawOrangeSpatter(ctx, width);
    return;
  }
  ctx.save(); ctx.translate(width+10,-7); ctx.rotate(-.57);
  for (let i=0; i<160; i++) {
    const y = (random()-.47)*41;
    const reach = 42+random()*44 + 11*(1-Math.min(1,Math.abs(y)/23));
    ctx.strokeStyle = i%6===0 ? "#00865d" : green;
    ctx.lineWidth=.55+random()*1.5; ctx.globalAlpha=.32+random()*.57;
    ctx.beginPath(); ctx.moveTo(-reach,y+random()*3);
    ctx.quadraticCurveTo(-34,y+4,12,y-2); ctx.stroke();
  }
  ctx.restore();
  for(let i=0; i<58; i++) {
    const distance=8+random()**1.7*95;
    const x=width-distance;
    const y=distance*.38 + (random()-.5)*40;
    ctx.fillStyle=i%7===0 ? "#eab447" : green;
    ctx.globalAlpha=.28+random()*.60;
    ctx.beginPath(); ctx.ellipse(x,y,.48+random()**2*2.6,.35+random()**2*1.8,-.52,0,Math.PI*2); ctx.fill();
  }
  ctx.globalAlpha=1;
  for (const [dx,y,rx,ry] of [[78,32,3.6,2.1],[94,26,1.8,1.5],[72,50,2.4,1.6],[49,43,1.2,1.5],[103,42,1,.7]]) {
    ctx.fillStyle=green;
    ctx.beginPath(); ctx.ellipse(width-dx,y,rx,ry,-.53,0,Math.PI*2); ctx.fill();
  }
  // The narrow orange crop edge follows the single's printed sleeve.
  ctx.strokeStyle="#e8753e"; ctx.lineWidth=3.4;
  ctx.strokeRect(1.7,1.7,width-3.4,height-3.4);
}

async function loadEntryway(sheet, drawing) {
  const bounds = sheet.getBoundingClientRect();
  const panel = sheet.querySelector(".art-page").getBoundingClientRect();
  const total = sheet.querySelector(".growth-total").getBoundingClientRect();
  const hem = parseFloat(getComputedStyle(sheet).getPropertyValue("--slip-hem"));
  const paperEdge = total.bottom - bounds.top + hem;
  const downHall = drawing !== "entryway";
  const ratio = (downHall ? 204 : 224) / 240;
  const right = panel.right - bounds.left;
  // Register the close side of the flight to the fold and the rug to the trim.
  const fitBelowLedger = drawing === "hallway-ink-edge" && sheet.classList.contains("live-wall");
  const width = fitBelowLedger ? Math.min(right, Math.max(0, bounds.height-paperEdge)/ratio)
    : downHall ? Math.max(right, (bounds.height-paperEdge+8)/ratio)
    : Math.min(panel.width-5, (bounds.height-paperEdge+23)/ratio);
  const x = fitBelowLedger ? 0 : downHall ? right-width : panel.left-bounds.left-5;
  const y = downHall ? bounds.height-width*ratio : paperEdge-23;
  const openEdge = drawing === "hallway-ink-edge";
  const lightSteps = openEdge || drawing === "hallway-light" || drawing === "hallway-bare";
  const file = lightSteps ? "hallway-print" : drawing;
  const plates = openEdge ? ["reserve-edge", "on-paper-edge"] : ["reserve", lightSteps ? "on-paper-light" : "on-paper"];
  const [reserve, ink] = await Promise.all(plates.map(async plate => {
    const image = new Image();
    image.src = "/member-detail/ikka/" + file + ".svg#" + plate;
    await image.decode();
    return image;
  }));
  return {x, y, width, height:width*ratio, reserve, ink, downHall};
}

// A clipped splash with a few satellite drops. Keep its longest reach above
// the banner and to the right of the activity heading.
function drawOrangeSpatter(ctx, width) {
  ctx.save();
  ctx.translate(width-16, 0);
  const splash=new Path2D(
    "M -52 -6 C -42 -3 -32 2 -28 4 Q -22 7 -31 7 L -38 8 " +
    "Q -40 10 -31 10 C -23 10 -19 9 -16 10 Q -11 12 -16 16 L -23 21 " +
    "Q -26 25 -20 23 C -13 20 -8 14 -4 15 Q 0 16 -1 21 Q 0 25 3 21 " +
    "Q 8 14 12 16 Q 15 17 17 22 L 22 22 L 22 -8 Z"
  );
  ctx.fillStyle="#e86d34"; ctx.fill(splash);
  ctx.clip(splash);
  ctx.fillStyle="#f89657";
  ctx.fill(new Path2D("M -48 -4 Q -10 14 24 4 L 24 -12 Z"));
  ctx.restore();
  ctx.save(); ctx.translate(width-16,0);
  ctx.fillStyle="#e86d34";
  for (const [x,y,rx,ry] of [[-56,8,3.6,1.9],[-45,14,1.5,1.1],[-34,24,3.1,1.8],
    [-17,29,1.45,1.05],[7,29,1.9,1.5],[-74,21,1.25,.95],[-61,27,.9,.7],[-27,32,.72,.62]]) {
    ctx.beginPath(); ctx.ellipse(x,y,rx,ry,-.39,0,Math.PI*2); ctx.fill();
  }
  ctx.restore();
}
