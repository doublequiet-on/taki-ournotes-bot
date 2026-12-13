// Alternate ink separation for the authored print layers. Preserve paper,
// alpha, and the five MV colours. Game artwork is served directly from disk.
const irisRamp = [
  [0, [55, 47, 116]], [64, [92, 75, 192]], [128, [139, 125, 226]],
  [192, [205, 195, 246]], [255, [251, 247, 255]]
];
const jadeRamp = [
  [0, [16, 68, 55]], [64, [24, 110, 82]], [128, [52, 148, 112]],
  [192, [162, 204, 179]], [255, [248, 251, 240]]
];
module.exports = function printInk(source, jade = false) {
  const ramp = jade ? jadeRamp : irisRamp;
  return source.replace(/#([0-9a-f]{6})([0-9a-f]{2})?\b/gi, (ink, rgb, alpha = "") => {
    const [r,g,b] = rgb.match(/../g).map(channel => parseInt(channel,16));
    if (g <= r + 3 || g <= b || rgb.toLowerCase() === "55909f") return ink;
    const tone = .22*r + .70*g + .08*b;
    const index = ramp.findIndex(([stop]) => stop >= tone);
    const [lo, low] = ramp[index-1], [hi, high] = ramp[index];
    const t = (tone-lo)/(hi-lo);
    return "#" + low.map((v,i) => Math.round(v+(high[i]-v)*t).toString(16).padStart(2,"0")).join("") + alpha;
  });
};
