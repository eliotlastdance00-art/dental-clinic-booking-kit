// Specialty scenes for "How treatment works". Pure SVG; the motion lives in css/motion.css and is driven by
// scrolling (animation-timeline: view()). Without support or with reduced motion, the final state is shown.
const TOOTH = "M20 6c-8 0-14 6-14 15 0 6 2 10 4 15 2 6 3 12 5 18 1 4 3 6 5 6 3 0 4-3 5-8l2-9c1-3 2-4 5-4s4 1 5 4l2 9c1 5 2 8 5 8 2 0 4-2 5-6 2-6 3-12 5-18 2-5 4-9 4-15 0-9-6-15-14-15-5 0-8 2-12 2S25 6 20 6z";

const ortho = () => {
  const xs = [42, 84, 126, 168, 210, 252];
  const crooked = [[-10, 8], [7, -6], [-6, 10], [9, -4], [-8, 7], [11, -8]];   // [rotate deg, offset y]
  return `
  <svg class="scene" viewBox="0 0 320 170" aria-hidden="true">
    <rect class="scene__gum" x="20" y="96" width="280" height="54" rx="27"/>
    ${xs.map((x, i) => `<rect class="scene__tooth s-anim s-crooked" style="--r:${crooked[i][0]}deg;--dy:${crooked[i][1]}px" x="${x}" y="40" width="34" height="66" rx="14"/>`).join("")}
    ${xs.map((x) => `<rect class="scene__bracket s-anim s-fade" x="${x + 11}" y="64" width="12" height="12" rx="3"/>`).join("")}
    <path class="scene__wire s-anim s-draw" style="--len:252" d="M 50 70 L 278 70"/>
  </svg>`;
};

const implant = () => `
  <svg class="scene" viewBox="0 0 320 190" aria-hidden="true">
    <rect class="scene__bone" x="20" y="110" width="280" height="66" rx="18"/>
    <rect class="scene__gum" x="20" y="96" width="280" height="26" rx="13"/>
    <rect class="scene__tooth" x="44" y="34" width="56" height="72" rx="20"/>
    <rect class="scene__tooth" x="220" y="34" width="56" height="72" rx="20"/>
    <g class="s-anim s-sink">
      <rect class="scene__implant" x="149" y="100" width="22" height="62" rx="6"/>
      ${[112, 124, 136, 148].map((y) => `<path class="scene__thread" d="M 145 ${y} L 175 ${y + 5}"/>`).join("")}
    </g>
    <rect class="scene__crown s-anim s-crown" x="132" y="40" width="56" height="62" rx="20"/>
  </svg>`;

const kids = () => `
  <svg class="scene" viewBox="0 0 320 190" aria-hidden="true">
    <g transform="translate(103 18) scale(1.8)"><path class="scene__tooth" d="${TOOTH}"/></g>
    <circle class="scene__eye" cx="142" cy="58" r="6"/><circle class="scene__eye" cx="178" cy="58" r="6"/>
    <circle class="scene__cheek s-anim s-fade" cx="128" cy="74" r="7"/><circle class="scene__cheek s-anim s-fade" cx="192" cy="74" r="7"/>
    <path class="scene__smile s-anim s-draw" style="--len:60" d="M 144 74 Q 160 88 176 74"/>
  </svg>`;

const general = () => `
  <svg class="scene" viewBox="0 0 320 190" aria-hidden="true">
    <defs><clipPath id="scene-tooth"><path transform="translate(103 18) scale(1.8)" d="${TOOTH}"/></clipPath></defs>
    <g transform="translate(103 18) scale(1.8)"><path class="scene__tooth" d="${TOOTH}"/></g>
    <g clip-path="url(#scene-tooth)"><rect class="scene__shine s-anim s-sweep" x="150" y="0" width="26" height="190"/></g>
    <path class="scene__spark s-anim s-pop" d="M 236 40 l 5 13 13 5 -13 5 -5 13 -5 -13 -13 -5 13 -5 z"/>
    <path class="scene__spark s-anim s-pop" style="--delay:1" d="M 84 120 l 3 8 8 3 -8 3 -3 8 -3 -8 -8 -3 8 -3 z"/>
  </svg>`;

const SCENES = { ortho, implant, kids, general };
export const scene = (kind) => (SCENES[kind] || general)();
