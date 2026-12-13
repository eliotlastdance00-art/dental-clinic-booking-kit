// Geometry of the tooth arch (pure math, no DOM). 16 upper + 16 lower teeth, FDI numbers.
// Viewer's left is the patient's right, as in a dental chart.
const WIDTH = { molar: 24, premolar: 18, canine: 16, lateral: 14, central: 17 };
const HEIGHT = { molar: 25, premolar: 27, canine: 31, lateral: 28, central: 30 };
const TYPE_BY_DISTANCE = ["molar", "molar", "molar", "premolar", "premolar", "canine", "lateral", "central"];

function jaw(numbers, cx, cy, rx, ry, upper) {
  const types = numbers.map((_, i) => TYPE_BY_DISTANCE[Math.min(i, 15 - i)]);
  const widths = types.map((t) => WIDTH[t] + 2);              // +2 = gap between teeth
  const totalW = widths.reduce((a, b) => a + b, 0);
  let acc = 0;
  return numbers.map((number, i) => {
    const t = (acc + widths[i] / 2) / totalW;                   // 0..1 along the arch
    acc += widths[i];
    const a = Math.PI + t * Math.PI;                            // 180°..360°
    const x = cx + rx * Math.cos(a);
    const y = upper ? cy + ry * Math.sin(a) : cy - ry * Math.sin(a);
    const deg = (a * 180) / Math.PI;
    const angle = upper ? deg + 90 : 90 - deg;                  // long axis points to the centre of the arch
    // order: 0 for the front teeth, 7 for the wisdom teeth; the intro animation waves outwards in this order
    return { number, type: types[i], x, y, w: WIDTH[types[i]], h: HEIGHT[types[i]], angle, order: 7 - Math.min(i, 15 - i) };
  });
}

export const UPPER = [18, 17, 16, 15, 14, 13, 12, 11, 21, 22, 23, 24, 25, 26, 27, 28];
export const LOWER = [48, 47, 46, 45, 44, 43, 42, 41, 31, 32, 33, 34, 35, 36, 37, 38];

export function archGeometry() {
  return {
    viewBox: "0 0 360 316",
    upper: jaw(UPPER, 180, 140, 148, 118, true),
    lower: jaw(LOWER, 180, 178, 134, 108, false),
    gumUpper: "M 32 140 A 148 118 0 0 1 328 140",
    gumLower: "M 46 178 A 134 108 0 0 0 314 178",
  };
}
