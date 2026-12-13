// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
// SPDX-License-Identifier: MPL-2.0
// Adapted from public Haneoka Gakuen Cassiopeia modules (TypeScript to JS,
// raw score strings in place of enums, flat skin 1, no Vue dependency).
// https://github.com/haneoka-gakuen/cassiopeia/blob/cda415ba147285e4cdc320bea1f53258432c3f11/src/core/geometry.ts
// https://github.com/haneoka-gakuen/cassiopeia-plugin-our-notes/tree/5492fc91ae4b8bbbaf067fd307d5a0735ed78d9a/src (core/chart.ts, assets/manifest.ts)
// https://github.com/haneoka-gakuen/cassiopeia-ui-vue/tree/af125332a69001fdb126c7f85714b1c331a8e9f7/src/vue (ChartOverview.vue, chartCanvasSkin.ts)
'use strict';
const LANE_COUNT=24;

function mirrorLane(pos, size) {
  return LANE_COUNT - pos - size;
}

/** FTLiveSimulator.LiveCalculator.GetNoteLineTypeEasing. */
function applyLineEase(ease, progress) {
  if (ease === "out") return (2 - progress) * progress;
  if (ease === "in") return progress * progress;
  return progress;
}

function rawEasePair(raw) {
  return Array.isArray(raw) ? [raw[0], raw[1]] : [raw, raw];
}

function easePair(note, fallback) {
  const [left, right] = rawEasePair(note.ease ?? fallback);
  return [left, right].map(value => value === "in" || value === "out" ? value : "linear");
}

function interpolateAutomaticNodes(nodes, fallback) {
  const shapes = nodes.map((node) =>
    typeof node.pos === "number" ? { pos: node.pos, size: node.size ?? 6 } : { pos: NaN, size: NaN },
  );
  for (let index = 0; index < nodes.length; index++) {
    if (typeof nodes[index]?.pos === "number") continue;
    let previous = index - 1;
    let next = index + 1;
    while (previous >= 0 && typeof nodes[previous]?.pos !== "number") previous--;
    while (next < nodes.length && typeof nodes[next]?.pos !== "number") next++;
    if (previous < 0 && next >= nodes.length) {
      shapes[index] = { pos: 0, size: nodes[index]?.size ?? 6 };
      continue;
    }
    if (previous < 0) {
      shapes[index] = { pos: shapes[next].pos, size: nodes[index]?.size ?? shapes[next].size };
      continue;
    }
    if (next >= nodes.length) {
      shapes[index] = { pos: shapes[previous].pos, size: nodes[index]?.size ?? shapes[previous].size };
      continue;
    }
    const head = shapes[previous];
    const tail = shapes[next];
    const headTick = nodes[previous]?.t ?? nodes[index]?.t ?? 0;
    const tailTick = nodes[next]?.t ?? nodes[index]?.t ?? 0;
    const progress = tailTick === headTick ? 0 : ((nodes[index]?.t ?? 0) - headTick) / (tailTick - headTick);
    const [leftEase, rightEase] = easePair(nodes[previous], fallback);
    const pos = head.pos + (tail.pos - head.pos) * applyLineEase(leftEase, progress);
    const headRight = head.pos + head.size;
    const tailRight = tail.pos + tail.size;
    const right = headRight + (tailRight - headRight) * applyLineEase(rightEase, progress);
    shapes[index] = { pos, size: right - pos };
  }
  return shapes;
}

function resolveLineOperation(
  note,
  index,
  count,
  kind) {
  const begin = index === 0;
  const end = index === count - 1;
  const visible = note.visible !== false;
  const automatic = note.pos === "auto";
  const subtype = note.type === "flick" ? "flick" : note.type === "trace" ? "trace" : "tap";
  if (kind === "long") {
    if (begin) {
      if (!visible) return "HiddenSlideBegin";
      return subtype === "flick"
        ? "SlideBeginFlick"
        : subtype === "trace"
          ? "SlideBeginTrace"
          : "SlideBegin";
    }
    if (end) {
      if (!visible) return "HiddenSlideEnd";
      return subtype === "flick"
        ? "SlideEndFlick"
        : subtype === "trace"
          ? "SlideEndTrace"
          : "SlideEnd";
    }
    if (automatic) return "SlideConnection";
    if (!visible) return "Hidden";
    return subtype === "trace" ? "SlideConnectionTrace" : "SlideConnection";
  }
  // A coincident tap/flick/trace is already painted from the standalone entry.
  if (begin) return "GuideBegin";
  if (end) return visible && subtype === "trace" ? "GuideEndTrace" : "GuideEnd";
  return visible || automatic ? "SlideConnectionTrace" : "Hidden";
}

function isJudged(type) {
  // NoteOperateTypeUtility.IsJudgementNote is operation-only: every operation
  // is judged except this explicit native exclusion set.
  return (
    type !== "None" &&
    type !== "HiddenSlideBegin" &&
    type !== "HiddenSlideEnd" &&
    type !== "GuideBegin" &&
    type !== "GuideEnd" &&
    type !== "ComboSkip" &&
    type !== "Hidden" &&
    type !== "InvalidHidden"
  );
}

function overviewKind(note) {
  switch (note.operateType) {
    case "Flick":
    case "SlideBeginFlick":
    case "SlideEndFlick":
    case "GuideBeginFlick":
      return note.direction === "left"
        ? "flick-left"
        : note.direction === "right"
          ? "flick-right"
          : "flick";
    case "SlideBegin":
    case "SlideBeginTrace":
    case "HiddenSlideBegin":
      return "slide-start";
    case "SlideEnd":
    case "SlideEndTrace":
    case "HiddenSlideEnd":
      return "slide-end";
    case "SlideConnection":
    case "SlideConnectionTrace":
    case "Combo":
      return "slide-node";
    case "Trace":
    case "GuideBeginTrace":
    case "GuideEndTrace":
      return "trace";
    case "GuideBegin":
    case "GuideEnd":
      return "guide";
    default:
      return "tap";
  }
}

const OUR_NOTES_SLIDE_LINE_STYLES={skin001: {
    normal: {
      colors: [
        [0.0, 0.3066037893295288, 0.4137139916419983, 1.0],
        [0.5499961852445259, 0.3152367174625397, 0.49328362941741943, 0.8679245114326477],
        [1.0, 0.30371129512786865, 0.537699818611145, 0.8584905862808228],
      ],
      alpha: [0.008819714656290532, 0.7843137383460999, 1.0, 0.7843137383460999],
    },
    guide: [0.60784316, 0.48627451, 1, 0.47058824],
    glow: {
      color: [0.13679248094558716, 0.8075256943702698, 1.0, 1.0],
      intensity: 0.5,
      falloff: 2.700000047683716,
      width: 1.0,
      disabledScale: 0.4000000059604645,
      enabledScale: 0.2800000011920929,
      pressedScale: 0.8700000047683716,
    },
  },
};

/** Creates the selected native palette over the complete authored line. */
function createChartCanvasRibbonStyle(
  context,
  kind,
  height,
  laneWidth,
  top = 0,
  source = OUR_NOTES_SLIDE_LINE_STYLES.skin001,
) {
  const rgba = (r, g, b, a) => `rgba(${r * 255}, ${g * 255}, ${b * 255}, ${a})`;
  if (kind === "guide") {
    return {
      fillStyle: rgba(...source.guide),
      strokeStyle: rgba(...source.guide),
      lineWidth: 0,
      alphaMultiplier: 1,
    };
  }
  const fillStyle = context.createLinearGradient(0, top + Math.max(height, 0.001), 0, top);
  const [start, startAlpha, end, endAlpha] = source.normal.alpha;
  for (const [time, r, g, b] of source.normal.colors) {
    const progress = Math.max(0, Math.min(1, (time - start) / (end - start)));
    fillStyle.addColorStop(time, rgba(r, g, b, startAlpha + (endAlpha - startAlpha) * progress));
  }
  const [r, g, b, a] = source.glow.color;
  return {
    fillStyle,
    strokeStyle: rgba(r, g, b, a * source.glow.intensity * source.glow.enabledScale),
    lineWidth: laneWidth / 10,
    alphaMultiplier: 1,
  };
}

/**
 * Draws one closed ribbon with an inside-only outline. Keeping the stroke
 * inside the authored polygon prevents sharp joins from protruding beyond
 * its endpoint notes.
 */
function drawChartCanvasRibbon(
  context,
  samples,
  style,
  alpha = 1,
) {
  if (samples.length < 2) return;
  context.save();
  context.beginPath();
  context.moveTo(samples[0].left, samples[0].y);
  for (let index = 1; index < samples.length; index++) {
    const sample = samples[index];
    context.lineTo(sample.left, sample.y);
  }
  for (let index = samples.length - 1; index >= 0; index--) {
    const sample = samples[index];
    context.lineTo(sample.right, sample.y);
  }
  context.closePath();
  context.globalAlpha *= Math.max(0, Math.min(1, alpha)) * style.alphaMultiplier;
  context.fillStyle = style.fillStyle;
  context.fill();
  if (style.lineWidth > 0) {
    context.save();
    context.clip();
    context.strokeStyle = style.strokeStyle;
    context.lineWidth = style.lineWidth * 2;
    context.lineJoin = "round";
    context.lineCap = "round";
    context.stroke();
    context.restore();
  }
  context.restore();
}
